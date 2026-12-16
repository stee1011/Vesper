import csv
import io
import json
import math
import os
import re
import secrets
import stat
import tempfile
import zipfile
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QGIS_PREFIX_PATH", "/usr")
os.environ.setdefault("PYTHONPATH", "/usr/share/qgis/python:/usr/share/qgis/python/plugins")

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import Response
from qgis.core import (
    Qgis,
    QgsApplication,
    QgsCategorizedSymbolRenderer,
    QgsFillSymbol,
    QgsGraduatedSymbolRenderer,
    QgsLayoutExporter,
    QgsLayoutItemLabel,
    QgsLayoutItemMap,
    QgsLayoutPoint,
    QgsLayoutSize,
    QgsMapLayer,
    QgsMarkerSymbol,
    QgsPrintLayout,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
    QgsRendererCategory,
    QgsRendererRange,
    QgsSingleBandPseudoColorRenderer,
    QgsSingleSymbolRenderer,
    QgsSymbol,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor, QFont
from osgeo import ogr

app = FastAPI(title="Vesper Headless QGIS Worker")
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_ARCHIVE_BYTES = 100 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 2000
MAX_MAP_BYTES = 12 * 1024 * 1024
MAX_FEATURES = 250_000
PALETTE = ("#147d92", "#d17839", "#775da6", "#bd4964", "#268567", "#5579b8")
QGIS_APPLICATION: QgsApplication | None = None


def _json_value(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)[:200]


def _ensure_qgis_initialized() -> None:
    global QGIS_APPLICATION
    if QGIS_APPLICATION is None:
        QGIS_APPLICATION = QgsApplication([], False)
        QGIS_APPLICATION.setPrefixPath("/usr", True)
        QGIS_APPLICATION.initQgis()


def _authorize(authorization: str | None) -> None:
    token = os.environ.get("GIS_WORKER_TOKEN", "")
    if not token or not secrets.compare_digest(authorization or "", f"Bearer {token}"):
        raise HTTPException(status_code=401, detail="Invalid GIS worker token")


def _safe_filename(filename: str) -> str:
    basename = Path(filename.replace("\\", "/")).name
    if not basename or len(basename) > 255 or any(ord(char) < 32 for char in basename):
        raise HTTPException(status_code=415, detail="Invalid geospatial filename")
    return basename


def _validate_input(data: bytes, filename: str) -> str:
    if not data or len(data) > MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail="Geospatial files must be between 1 byte and 20 MB")
    suffix = Path(filename).suffix.lower()
    if suffix == ".geojson":
        try:
            parsed = json.loads(data)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise HTTPException(status_code=415, detail="The GeoJSON file is not valid JSON") from error
        if not isinstance(parsed, dict) or parsed.get("type") not in {"FeatureCollection", "Feature"}:
            raise HTTPException(status_code=415, detail="Upload a GeoJSON Feature or FeatureCollection")
    elif suffix == ".gpkg":
        if not data.startswith(b"SQLite format 3\x00"):
            raise HTTPException(status_code=415, detail="The GeoPackage file is not a valid SQLite database")
    elif suffix in {".tif", ".tiff"}:
        if not (
            data.startswith((b"II*\x00", b"MM\x00*"))
            or data.startswith((b"II+\x00", b"MM\x00+"))
        ):
            raise HTTPException(status_code=415, detail="The file does not have a valid TIFF signature")
    elif suffix == ".csv":
        try:
            text = data.decode("utf-8-sig")
            rows = csv.reader(io.StringIO(text))
            columns = next(rows, [])
        except (UnicodeDecodeError, csv.Error) as error:
            raise HTTPException(status_code=415, detail="CSV files must be valid UTF-8 text") from error
        if not columns or len(columns) > 500:
            raise HTTPException(status_code=415, detail="CSV must have between 1 and 500 columns")
    elif suffix == ".zip":
        if not data.startswith(b"PK"):
            raise HTTPException(status_code=415, detail="Shapefile archives must be ZIP files")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                entries = archive.infolist()
                files = []
                expanded_size = 0
                for entry in entries:
                    path = PurePosixPath(entry.filename.replace("\\", "/"))
                    if (
                        path.is_absolute()
                        or ".." in path.parts
                        or stat.S_ISLNK(entry.external_attr >> 16)
                    ):
                        raise HTTPException(status_code=415, detail="ZIP contains an unsafe archive path")
                    if not entry.is_dir():
                        files.append(path.name)
                        expanded_size += entry.file_size
                        if entry.file_size > max(entry.compress_size, 1) * 200:
                            raise HTTPException(status_code=415, detail="ZIP contains an unsafe compression ratio")
                if (
                    len(entries) > MAX_ARCHIVE_ENTRIES
                    or expanded_size > MAX_ARCHIVE_BYTES
                    or not any(name.lower().endswith(".shp") for name in files)
                ):
                    raise HTTPException(status_code=415, detail="ZIP must contain a shapefile within safety limits")
                shape_files = [name for name in files if name.lower().endswith(".shp")]
                for shape_file in shape_files:
                    stem = shape_file[:-4].casefold()
                    companions = {name.casefold() for name in files if name.rsplit(".", 1)[0].casefold() == stem}
                    if not {f"{stem}.shx", f"{stem}.dbf"}.issubset(companions):
                        raise HTTPException(status_code=415, detail="Shapefiles require matching .shx and .dbf files")
        except zipfile.BadZipFile as error:
            raise HTTPException(status_code=415, detail="Shapefile archive is not a valid ZIP file") from error
    else:
        raise HTTPException(
            status_code=415,
            detail="Supported GIS uploads are GeoJSON, GeoPackage, zipped Shapefile, CSV, and GeoTIFF",
        )
    return suffix


def _extract_shapefile(data: bytes, directory: Path) -> Path:
    target_root = directory.resolve()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for entry in archive.infolist():
            if entry.is_dir():
                continue
            destination = (directory / entry.filename.replace("\\", "/")).resolve()
            if target_root not in destination.parents:
                raise HTTPException(status_code=415, detail="Shapefile archive contains an unsafe path")
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as source, destination.open("wb") as target:
                target.write(source.read(MAX_FILE_BYTES + 1))
                if destination.stat().st_size > MAX_FILE_BYTES:
                    raise HTTPException(status_code=413, detail="An extracted shapefile component exceeds 20 MB")
    shapefiles = sorted(directory.rglob("*.shp"))
    if not shapefiles:
        shapefiles = sorted(directory.rglob("*.SHP"))
    if not shapefiles:
        raise HTTPException(status_code=415, detail="No shapefile was found in the ZIP archive")
    return shapefiles[0]


def _csv_layer(path: Path, longitude_field: str, latitude_field: str) -> QgsVectorLayer:
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        fields = reader.fieldnames or []
    if not longitude_field or not latitude_field:
        raise HTTPException(
            status_code=422,
            detail=f"CSV map rendering requires longitude_field and latitude_field. CSV fields: {fields[:80]}",
        )
    if longitude_field not in fields or latitude_field not in fields:
        raise HTTPException(status_code=422, detail="Selected coordinate columns are not present in the CSV")
    uri = (
        f"file://{quote(str(path))}?type=csv&detectTypes=yes"
        f"&xField={quote(longitude_field)}&yField={quote(latitude_field)}"
        "&crs=EPSG:4326&spatialIndex=no&subsetIndex=no&watchFile=no"
    )
    layer = QgsVectorLayer(uri, path.stem, "delimitedtext")
    if not layer.isValid():
        raise HTTPException(status_code=422, detail="QGIS could not load CSV coordinates as points")
    return layer


def _load_layer(
    path: Path,
    suffix: str,
    directory: Path,
    layer_name: str,
    longitude_field: str,
    latitude_field: str,
) -> QgsMapLayer:
    source = path
    if suffix == ".zip":
        source = _extract_shapefile(path.read_bytes(), directory / "shapefile")
        suffix = ".shp"
    if suffix == ".csv":
        return _csv_layer(source, longitude_field, latitude_field)
    if suffix in {".tif", ".tiff"}:
        layer = QgsRasterLayer(str(source), source.stem, "gdal")
    else:
        source_uri = str(source)
        if suffix == ".gpkg" and layer_name:
            if not re.fullmatch(r"[\w .()-]{1,128}", layer_name, re.UNICODE):
                raise HTTPException(status_code=422, detail="Invalid GeoPackage layer name")
            source_uri = f"{source}|layername={layer_name}"
        layer = QgsVectorLayer(source_uri, layer_name or source.stem, "ogr")
    if not layer.isValid():
        raise HTTPException(status_code=422, detail="QGIS could not open this dataset as a valid layer")
    return layer


def _layer_metadata(layer: QgsMapLayer) -> dict[str, Any]:
    result: dict[str, Any] = {
        "name": layer.name(),
        "layer_type": "raster" if isinstance(layer, QgsRasterLayer) else "vector",
        "crs": layer.crs().authid() or layer.crs().description(),
        "extent": layer.extent().toString(),
    }
    if isinstance(layer, QgsRasterLayer):
        result.update({
            "width": layer.width(),
            "height": layer.height(),
            "bands": layer.bandCount(),
            "data_type": layer.dataProvider().dataType(1).name if layer.bandCount() else None,
        })
        return result
    result["geometry_type"] = QgsWkbTypes.displayString(layer.wkbType())
    result["feature_count"] = layer.featureCount()
    result["fields"] = [
        {"name": field.name(), "type": field.typeName()}
        for field in layer.fields()
    ][:100]
    samples = []
    numeric_values: dict[str, list[float]] = {}
    for index, field in enumerate(layer.fields()):
        if field.isNumeric():
            numeric_values[field.name()] = []
    for feature_index, feature in enumerate(layer.getFeatures()):
        if feature_index >= 5000:
            break
        if feature_index < 5:
            samples.append({
                field.name(): _json_value(feature[field.name()])
                for field in list(layer.fields())[:20]
            })
        if feature_index < 100:
            for name in numeric_values:
                value = feature[name]
                if isinstance(value, (int, float)) and math.isfinite(value):
                    numeric_values[name].append(float(value))
    result["sample_attributes"] = samples
    result["numeric_summary"] = {
        name: {
            "count": len(values),
            "min": min(values),
            "max": max(values),
            "mean": sum(values) / len(values),
        }
        for name, values in numeric_values.items()
        if values
    }
    return result


def _gpkg_layers(path: Path) -> list[str]:
    dataset = ogr.Open(str(path), 0)
    if dataset is None:
        return []
    try:
        return [dataset.GetLayerByIndex(index).GetName() for index in range(dataset.GetLayerCount())][:100]
    finally:
        dataset = None


def _csv_metadata(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            fields = reader.fieldnames or []
            samples = []
            numeric = {name: [] for name in fields[:100]}
            for index, row in enumerate(reader):
                if index >= 100:
                    break
                if index < 5:
                    samples.append({
                        key: _json_value(value)
                        for key, value in list(row.items())[:20]
                    })
                if index < 100:
                    for name in numeric:
                        try:
                            value = float(row.get(name, ""))
                        except (TypeError, ValueError):
                            continue
                        if math.isfinite(value):
                            numeric[name].append(value)
    except (UnicodeDecodeError, csv.Error) as error:
        raise HTTPException(status_code=415, detail="Could not read the CSV file") from error
    coordinate_candidates = [
        name for name in fields
        if name.casefold() in {"lon", "lng", "long", "longitude", "x", "lat", "latitude", "y"}
    ]
    return {
        "name": path.stem,
        "layer_type": "csv",
        "crs": "EPSG:4326 for coordinate plotting",
        "fields": [{"name": name, "type": "number" if numeric.get(name) else "text"} for name in fields[:100]],
        "coordinate_field_candidates": coordinate_candidates,
        "sample_attributes": samples,
        "numeric_summary": {
            name: {
                "count": len(values),
                "min": min(values),
                "max": max(values),
                "mean": sum(values) / len(values),
            }
            for name, values in numeric.items()
            if values
        },
    }


def _format_layer(
    layer: QgsVectorLayer,
    field_name: str,
    style: str,
) -> dict[str, Any]:
    if style == "points":
        if layer.geometryType() != QgsWkbTypes.PointGeometry:
            raise HTTPException(status_code=422, detail="Point styling requires a point layer")
        field_name = ""
    if not field_name:
        color = QColor(PALETTE[0])
        symbol = QgsSymbol.defaultSymbol(layer.geometryType())
        symbol.setColor(color)
        layer.setRenderer(QgsSingleSymbolRenderer(symbol))
        return {"style": "single-symbol", "field": None}
    field_index = layer.fields().indexFromName(field_name)
    if field_index < 0:
        raise HTTPException(status_code=422, detail=f"Field '{field_name}' is not present in this layer")
    field = layer.fields()[field_index]
    values = []
    for feature in layer.getFeatures():
        value = feature[field_name]
        if value is not None and value != "":
            values.append(value)
        if len(values) >= MAX_FEATURES:
            break
    if not values:
        raise HTTPException(status_code=422, detail=f"Field '{field_name}' has no values to style")
    is_numeric = field.isNumeric() and all(
        isinstance(value, (int, float)) and math.isfinite(value)
        for value in values[:1000]
    )
    if style == "choropleth" and not is_numeric:
        raise HTTPException(status_code=422, detail="Choropleth styling requires a numeric field")
    if style == "categories" or not is_numeric:
        counts = Counter(values)
        if len(counts) > 12:
            raise HTTPException(status_code=422, detail="Categorical styling is limited to 12 unique values")
        categories = []
        for index, value in enumerate(sorted(counts)):
            symbol = QgsSymbol.defaultSymbol(layer.geometryType())
            symbol.setColor(QColor(PALETTE[index % len(PALETTE)]))
            categories.append(QgsRendererCategory(value, symbol, f"{value} ({counts[value]})"))
        layer.setRenderer(QgsCategorizedSymbolRenderer(field_name, categories))
        return {"style": "categories", "field": field_name, "categories": len(categories)}
    if style not in {"auto", "choropleth"}:
        raise HTTPException(status_code=422, detail="Choose auto, choropleth, categories, or points styling")
    sorted_values = sorted(float(value) for value in values)
    class_count = min(5, len(set(sorted_values)))
    if class_count <= 1:
        symbol = QgsSymbol.defaultSymbol(layer.geometryType())
        symbol.setColor(QColor(PALETTE[0]))
        layer.setRenderer(QgsSingleSymbolRenderer(symbol))
        return {"style": "single-value", "field": field_name, "min": sorted_values[0], "max": sorted_values[0]}
    ranges = []
    for class_index in range(class_count):
        start = round(class_index * len(sorted_values) / class_count)
        end = max(start, round((class_index + 1) * len(sorted_values) / class_count) - 1)
        lower = sorted_values[start]
        upper = sorted_values[end]
        symbol = QgsSymbol.defaultSymbol(layer.geometryType())
        symbol.setColor(QColor(PALETTE[class_index % len(PALETTE)]))
        ranges.append(QgsRendererRange(lower, upper, symbol, f"{lower:g} – {upper:g}"))
    renderer = QgsGraduatedSymbolRenderer(field_name, ranges)
    layer.setRenderer(renderer)
    return {
        "style": "quantile-choropleth",
        "field": field_name,
        "classes": class_count,
        "min": sorted_values[0],
        "max": sorted_values[-1],
    }


def _render_map(
    layer: QgsMapLayer,
    title: str,
    field_name: str,
    style: str,
    output_path: Path,
) -> dict[str, Any]:
    if isinstance(layer, QgsVectorLayer):
        styling = _format_layer(layer, field_name, style)
    else:
        if field_name or style not in {"auto", "raster"}:
            raise HTTPException(status_code=422, detail="Raster maps use the source raster's native band styling")
        styling = {"style": "raster-native"}
    project = QgsProject.instance()
    project.clear()
    project.addMapLayer(layer)
    layout = QgsPrintLayout(project)
    layout.initializeDefaults()
    layout.pageCollection().pages()[0].setPageSize(QgsLayoutSize(297, 210))

    heading = QgsLayoutItemLabel(layout)
    heading.setText(title)
    heading.setMode(QgsLayoutItemLabel.ModeFont)
    heading.setFont(QFont("DejaVu Sans", 20, QFont.DemiBold))
    heading.setHAlign(Qt.AlignLeft)
    layout.addLayoutItem(heading)
    heading.attemptMove(QgsLayoutPoint(12, 7))
    heading.attemptResize(QgsLayoutSize(270, 14))

    map_item = QgsLayoutItemMap(layout)
    layout.addLayoutItem(map_item)
    map_item.attemptMove(QgsLayoutPoint(12, 25))
    map_item.attemptResize(QgsLayoutSize(273, 172))
    map_item.setLayers([layer])
    map_item.setKeepLayerSet(True)
    map_item.setCrs(layer.crs())
    map_item.setFrameEnabled(True)
    map_item.setFrameStrokeColor(QColor("#c8d3dd"))
    extent = layer.extent()
    extent_values = (
        extent.xMinimum(),
        extent.yMinimum(),
        extent.xMaximum(),
        extent.yMaximum(),
    )
    if extent.isEmpty() or not all(math.isfinite(value) for value in extent_values):
        raise HTTPException(status_code=422, detail="The selected layer has no finite map extent")
    extent.scale(1.12)
    map_item.zoomToExtent(extent)
    layout.setName("Vesper map")
    exporter = QgsLayoutExporter(layout)
    settings = QgsLayoutExporter.ImageExportSettings()
    settings.dpi = 144
    result = exporter.exportToImage(str(output_path), settings)
    if result != QgsLayoutExporter.Success or not output_path.is_file():
        raise HTTPException(status_code=500, detail="QGIS could not render the map image")
    if output_path.stat().st_size > MAX_MAP_BYTES:
        raise HTTPException(status_code=413, detail="Rendered map exceeds the 12 MB output limit")
    crs = layer.crs().authid() or layer.crs().description()
    project.clear()
    return {"styling": styling, "crs": crs}


def _process(
    data: bytes,
    filename: str,
    action: str,
    title: str = "",
    field_name: str = "",
    style: str = "auto",
    layer_name: str = "",
    longitude_field: str = "",
    latitude_field: str = "",
) -> tuple[dict[str, Any], bytes | None]:
    safe_name = _safe_filename(filename)
    suffix = _validate_input(data, safe_name)
    if action not in {"inspect", "render"}:
        raise HTTPException(status_code=422, detail="GIS action must be inspect or render")
    with tempfile.TemporaryDirectory(prefix="vesper-gis-") as directory_name:
        directory = Path(directory_name)
        path = directory / safe_name
        path.write_bytes(data)
        if suffix == ".csv" and action == "inspect":
            metadata = _csv_metadata(path)
            if not metadata["coordinate_field_candidates"]:
                metadata["note"] = "No common longitude/latitude column names detected. Provide the exact coordinate fields to render."
            return metadata, None
        _ensure_qgis_initialized()
        layer = _load_layer(
            path,
            suffix,
            directory,
            layer_name,
            longitude_field,
            latitude_field,
        )
        metadata = _layer_metadata(layer)
        if suffix == ".gpkg":
            metadata["available_layers"] = _gpkg_layers(path)
        if action == "inspect":
            return metadata, None
        if not isinstance(layer, QgsVectorLayer) and not isinstance(layer, QgsRasterLayer):
            raise HTTPException(status_code=422, detail="QGIS loaded an unsupported layer type")
        render_metadata = _render_map(
            layer,
            title.strip()[:160] or layer.name(),
            field_name,
            style,
            directory / "map.png",
        )
        metadata.update(render_metadata)
        return metadata, (directory / "map.png").read_bytes()


def _read_upload(filename: str, data: bytes) -> tuple[str, bytes]:
    filename = _safe_filename(filename)
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail="Geospatial files must be smaller than 20 MB")
    return filename, data


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "qgis_version": Qgis.QGIS_VERSION}


@app.post("/inspect")
async def inspect_dataset(
    file: UploadFile = File(...),
    authorization: str | None = Header(default=None),
    layer_name: str = Form(default="", max_length=128),
    longitude_field: str = Form(default="", max_length=128),
    latitude_field: str = Form(default="", max_length=128),
) -> dict[str, Any]:
    _authorize(authorization)
    filename, data = _read_upload(file.filename or "", await file.read(MAX_FILE_BYTES + 1))
    metadata, _ = _process(
        data,
        filename,
        "inspect",
        layer_name=layer_name,
        longitude_field=longitude_field,
        latitude_field=latitude_field,
    )
    return metadata


@app.post("/render")
async def render_dataset(
    file: UploadFile = File(...),
    authorization: str | None = Header(default=None),
    title: str = Form(default="", max_length=160),
    field_name: str = Form(default="", max_length=128),
    style: str = Form(default="auto"),
    layer_name: str = Form(default="", max_length=128),
    longitude_field: str = Form(default="", max_length=128),
    latitude_field: str = Form(default="", max_length=128),
) -> Response:
    _authorize(authorization)
    filename, data = _read_upload(file.filename or "", await file.read(MAX_FILE_BYTES + 1))
    metadata, image = _process(
        data,
        filename,
        "render",
        title=title,
        field_name=field_name,
        style=style,
        layer_name=layer_name,
        longitude_field=longitude_field,
        latitude_field=latitude_field,
    )
    if image is None:
        raise HTTPException(status_code=500, detail="QGIS produced no map image")
    header_metadata = {
        key: metadata[key]
        for key in ("name", "layer_type", "geometry_type", "crs", "styling")
        if key in metadata
    }
    encoded_metadata = json.dumps(header_metadata, ensure_ascii=True, separators=(",", ":"))
    return Response(
        content=image,
        media_type="image/png",
        headers={"X-Map-Metadata": encoded_metadata},
    )
