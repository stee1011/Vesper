from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..core.model_registry import (
    encrypt_api_key,
    get_registered_model,
    is_developer,
    is_google_model,
    is_groq_model,
)
from ..core.dependencies import get_current_user
from ..models.database import Conversation, SharedSkill, SystemModel, User, UserSettings, get_db
from ..schemas.schemas import (
    SharedSkillCreate,
    SharedSkillResponse,
    SharedSkillUpdate,
    SystemModelAdminResponse,
    SystemModelCreate,
    SystemModelUpdate,
)
from ..core.config import settings

router = APIRouter()


def _require_developer(user: User) -> None:
    if not is_developer(user):
        raise HTTPException(status_code=403, detail="Developer access required")


def _response(model: SystemModel) -> dict[str, object]:
    return {
        "id": model.id,
        "model_id": model.model_id,
        "name": model.name,
        "description": model.description,
        "api_url": model.api_url,
        "has_api_key": bool(model.encrypted_api_key),
        "supports_images": model.supports_images,
        "tier": model.tier,
    }


@router.get("/developer/models", response_model=list[SystemModelAdminResponse])
def list_registered_models(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _require_developer(user)
    models = db.scalars(select(SystemModel).order_by(SystemModel.name.asc())).all()
    return [_response(model) for model in models]


@router.post(
    "/developer/models",
    response_model=SystemModelAdminResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_registered_model(
    payload: SystemModelCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _require_developer(user)
    if (
        payload.model_id
        in {
            settings.nvidia_model,
            settings.nemotron_model,
            settings.minimax_model,
            settings.premium_model,
        }
        or is_google_model(payload.model_id)
        or is_groq_model(payload.model_id)
        or get_registered_model(db, payload.model_id)
    ):
        raise HTTPException(status_code=409, detail="That model ID is already registered")
    try:
        encrypted_key = encrypt_api_key(payload.api_key.get_secret_value())
    except RuntimeError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    model = SystemModel(
        model_id=payload.model_id,
        name=payload.name.strip(),
        description=payload.description.strip(),
        api_url=payload.api_url,
        encrypted_api_key=encrypted_key,
        supports_images=payload.supports_images,
        tier=payload.tier,
    )
    db.add(model)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail="That model ID is already registered") from error
    db.refresh(model)
    return _response(model)


@router.patch(
    "/developer/models/{registered_model_id}",
    response_model=SystemModelAdminResponse,
)
def update_registered_model(
    registered_model_id: int,
    payload: SystemModelUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _require_developer(user)
    model = db.get(SystemModel, registered_model_id)
    if not model:
        raise HTTPException(status_code=404, detail="Registered model not found")
    updates = payload.model_dump(exclude_unset=True, exclude={"api_key"})
    for field, value in updates.items():
        if value is not None:
            setattr(model, field, value.strip() if isinstance(value, str) else value)
    if payload.api_key is not None:
        try:
            model.encrypted_api_key = encrypt_api_key(payload.api_key.get_secret_value())
        except RuntimeError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
    db.commit()
    db.refresh(model)
    return _response(model)


@router.delete("/developer/models/{registered_model_id}")
def delete_registered_model(
    registered_model_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _require_developer(user)
    model = db.get(SystemModel, registered_model_id)
    if not model:
        raise HTTPException(status_code=404, detail="Registered model not found")
    in_use = db.scalar(
        select(Conversation.id)
        .where(Conversation.model == model.model_id)
        .limit(1)
    )
    preferred_by_user = db.scalar(
        select(UserSettings.user_id)
        .where(UserSettings.preferred_model == model.model_id)
        .limit(1)
    )
    if in_use is not None or preferred_by_user is not None:
        raise HTTPException(
            status_code=409,
            detail="This model is used by existing conversations; change those conversations before deleting it",
        )
    db.delete(model)
    db.commit()
    return {"status": "ok"}


@router.get("/developer/skills", response_model=list[SharedSkillResponse])
def list_shared_skills(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _require_developer(user)
    return db.scalars(select(SharedSkill).order_by(SharedSkill.name.asc())).all()


@router.post(
    "/developer/skills",
    response_model=SharedSkillResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_shared_skill(
    payload: SharedSkillCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _require_developer(user)
    duplicate = db.scalar(
        select(SharedSkill.id).where(func.lower(SharedSkill.name) == payload.name.lower())
    )
    if duplicate is not None:
        raise HTTPException(status_code=409, detail="A shared skill with that name already exists")
    skill = SharedSkill(**payload.model_dump())
    db.add(skill)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail="A shared skill with that name already exists") from error
    db.refresh(skill)
    return skill


@router.patch("/developer/skills/{skill_id}", response_model=SharedSkillResponse)
def update_shared_skill(
    skill_id: int,
    payload: SharedSkillUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _require_developer(user)
    skill = db.get(SharedSkill, skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail="Shared skill not found")
    updates = payload.model_dump(exclude_unset=True)
    if updates.get("name") is not None:
        duplicate = db.scalar(
            select(SharedSkill.id).where(
                func.lower(SharedSkill.name) == updates["name"].lower(),
                SharedSkill.id != skill_id,
            )
        )
        if duplicate is not None:
            raise HTTPException(status_code=409, detail="A shared skill with that name already exists")
    for field, value in updates.items():
        if value is not None:
            setattr(skill, field, value)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail="A shared skill with that name already exists") from error
    db.refresh(skill)
    return skill


@router.delete("/developer/skills/{skill_id}")
def delete_shared_skill(
    skill_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _require_developer(user)
    skill = db.get(SharedSkill, skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail="Shared skill not found")
    db.delete(skill)
    db.commit()
    return {"status": "ok"}
