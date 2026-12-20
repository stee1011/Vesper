/* =====================================================
   VESPER — script.js
   0 Setup · 1 Three.js space · 2 Loader · 3 Cursor/magnet
   4 Scroll story (sections 01–06) · 5 Nav
   ===================================================== */
(() => {
'use strict';
gsap.registerPlugin(ScrollTrigger);
const $ = (s, c = document) => c.querySelector(s);
const $$ = (s, c = document) => [...c.querySelectorAll(s)];
const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
const isMobile = matchMedia('(max-width: 820px)').matches;
const autoScrollEvents = ['wheel', 'touchstart', 'pointerdown', 'keydown'];
let autoScrollTween = null, autoScrollCancelled = false;
const mouse = { x: 0, y: 0 };
let scrollP = 0, hz = { v: 0 }, vel = 0;

function stopAutoScroll() {
  autoScrollCancelled = true;
  autoScrollTween?.kill();
  autoScrollTween = null;
  autoScrollEvents.forEach(eventName => removeEventListener(eventName, stopAutoScroll));
}

function startAutoScroll() {
  if (reduce || autoScrollCancelled) return;
  ScrollTrigger.refresh();
  requestAnimationFrame(() => {
    if (autoScrollCancelled) return;
    const progress = { y: scrollY };
    const end = Math.max(0, document.documentElement.scrollHeight - innerHeight);
    const distance = end - progress.y;
    if (distance <= 0) return stopAutoScroll();

    autoScrollTween = gsap.to(progress, {
      y: end,
      duration: Math.max(20, Math.min(60, distance / 320)),
      ease: 'none',
      onUpdate: () => scrollTo(0, progress.y),
      onComplete: stopAutoScroll,
    });
  });
}

if (!reduce) autoScrollEvents.forEach(eventName => addEventListener(eventName, stopAutoScroll, { passive: true }));

/* ---------- 1. THREE.JS : starfield, planet, ring ---------- */
const canvas = $('#space');
const renderer = new THREE.WebGLRenderer({ canvas, antialias: !isMobile, alpha: true, powerPreference: 'high-performance' });
renderer.setPixelRatio(Math.min(devicePixelRatio, isMobile ? 1.5 : 2));
const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(55, 1, 0.1, 900);
camera.position.z = 8;

const dot = (() => { // soft round sprite
  const c = document.createElement('canvas'); c.width = c.height = 64;
  const g = c.getContext('2d'), r = g.createRadialGradient(32, 32, 0, 32, 32, 32);
  r.addColorStop(0, '#fff'); r.addColorStop(.25, 'rgba(255,255,255,.6)'); r.addColorStop(1, 'rgba(255,255,255,0)');
  g.fillStyle = r; g.fillRect(0, 0, 64, 64); return new THREE.CanvasTexture(c);
})();

function makeStars(n, spread, depth, size) {
  const pos = new Float32Array(n * 3), col = new Float32Array(n * 3), c = new THREE.Color();
  for (let i = 0; i < n; i++) {
    pos.set([(Math.random() - .5) * spread, (Math.random() - .5) * spread, -Math.random() * depth + 40], i * 3);
    c.setHSL(.55 + Math.random() * .2, .6, .65 + Math.random() * .35); col.set([c.r, c.g, c.b], i * 3);
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.BufferAttribute(pos, 3)); g.setAttribute('color', new THREE.BufferAttribute(col, 3));
  return new THREE.Points(g, new THREE.PointsMaterial({ size, map: dot, vertexColors: true, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, sizeAttenuation: true }));
}
const stars = makeStars(isMobile ? 900 : 2600, 260, 520, 1.6);
const dust = makeStars(isMobile ? 120 : 350, 40, 40, 0.5); dust.position.z = 0;
scene.add(stars, dust);

// planet: supplied moon image as the surface texture
const planet = new THREE.Group(); planet.visible = false; scene.add(planet);
const tex = new THREE.TextureLoader().load('assets/jupiter.png'); tex.anisotropy = 4;
// Jupiter: background-free cut-out disc that always faces the camera
const body = new THREE.Mesh(new THREE.PlaneGeometry(4.3, 4.3), new THREE.MeshBasicMaterial({ map: tex, transparent: true, alphaTest: .35, depthWrite: true }));
const atmo = new THREE.Mesh(new THREE.SphereGeometry(2.35, 48, 48), new THREE.ShaderMaterial({
  transparent: true, side: THREE.BackSide, blending: THREE.AdditiveBlending, depthWrite: false,
  vertexShader: 'varying vec3 n;void main(){n=normalize(normalMatrix*normal);gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}',
  fragmentShader: 'varying vec3 n;void main(){float i=pow(.72-dot(n,vec3(0,0,1.)),3.);gl_FragColor=vec4(1.,.55,.25,1.)*i*1.5+vec4(.5,.35,1.,1.)*i*.5;}'
}));
// gravitational ring: particles in a tilted annulus
const RN = isMobile ? 2500 : 9000, rp = new Float32Array(RN * 3), rc = new Float32Array(RN * 3), cc = new THREE.Color();
for (let i = 0; i < RN; i++) {
  const a = Math.random() * 6.283, r = 3 + Math.pow(Math.random(), 1.6) * 2.8;
  rp.set([Math.cos(a) * r, (Math.random() - .5) * .08, Math.sin(a) * r], i * 3);
  cc.lerpColors(new THREE.Color('#ff7a2e'), new THREE.Color('#8b5cf6'), (r - 3) / 2.8); rc.set([cc.r, cc.g, cc.b], i * 3);
}
const rg = new THREE.BufferGeometry();
rg.setAttribute('position', new THREE.BufferAttribute(rp, 3)); rg.setAttribute('color', new THREE.BufferAttribute(rc, 3));
const ring = new THREE.Points(rg, new THREE.PointsMaterial({ size: .05, map: dot, vertexColors: true, transparent: true, opacity: .9, depthWrite: false, blending: THREE.AdditiveBlending }));
ring.rotation.set(1.25, 0, .35);
planet.add(body, atmo, ring);
scene.add(new THREE.AmbientLight(0x1a1f55, 1.2));
const sun = new THREE.DirectionalLight(0xffffff, 2.4); sun.position.set(-6, 3, 5); scene.add(sun);
const rim = new THREE.PointLight(0xff7a2e, 55, 40); rim.position.set(6, -2, 2); scene.add(rim);

function resize() { const w = innerWidth, h = innerHeight; renderer.setSize(w, h, false); camera.aspect = w / h; camera.updateProjectionMatrix(); }
addEventListener('resize', resize); resize();
addEventListener('pointermove', e => { mouse.x = e.clientX / innerWidth - .5; mouse.y = e.clientY / innerHeight - .5; });

let running = true, t0 = performance.now();
document.addEventListener('visibilitychange', () => { running = !document.hidden; if (running) loop(); });
function loop() {
  if (!running) return; requestAnimationFrame(loop);
  const t = (performance.now() - t0) / 1000;
  stars.rotation.z = t * .006 + scrollP * .6; stars.position.z = scrollP * 180;
  dust.rotation.y = t * .02; dust.position.y = -scrollP * 12;
  camera.position.x += (mouse.x * 1.4 - camera.position.x) * .04;
  camera.position.y += (-mouse.y * 1.0 - camera.position.y) * .04;
  camera.lookAt(0, 0, -10);
  if (planet.visible) { body.rotation.z = Math.sin(t * .3) * .03; body.rotation.y = Math.sin(t * .2) * .12; ring.rotation.z = .35 + t * .03; ring.rotation.y = t * .06; atmo.scale.setScalar(1 + Math.sin(t * 1.2) * .015); }
  renderer.render(scene, camera);
}
loop();

/* ---------- 2. LOADER → ENTRANCE ---------- */
const count = { v: 0 }, ldn = $('#ldn');
const heroChars = $('.chars');
heroChars.innerHTML = [...heroChars.textContent].map(c => `<span class="c">${c}</span>`).join('');
$$('.kicker .ln').forEach(l => l.innerHTML = `<span>${l.textContent}</span>`);
$$('.ui-title .ln, .arr-h .ln').forEach(l => l.innerHTML = `<span>${l.innerHTML}</span>`);
gsap.set('.hero-img', { opacity: 0, scale: 1.25 });
gsap.set('.mega .c', { yPercent: 120, rotateZ: 8, opacity: 0 });
gsap.set(['.kicker .ln>span', '.ui-title .ln>span', '.arr-h .ln>span'], { yPercent: 110 });
gsap.set(['.sub', '.scroll-ind', '.hero .label', '.nav'], { opacity: 0 });

const intro = gsap.timeline({ onComplete: initScroll })
  .to(count, { v: 100, duration: reduce ? .2 : 1.8, ease: 'power2.inOut', onUpdate: () => { const v = Math.round(count.v); ldn.textContent = String(v).padStart(3, '0'); $('.ld-line b').style.width = v + '%'; } })
  .to('.ld-mark .g1', { x: 14, duration: .08, repeat: 5, yoyo: true }, .3).to('.ld-mark .g2', { x: -14, duration: .08, repeat: 5, yoyo: true }, .3)
  .to('#loader > *', { opacity: 0, y: -20, duration: .5, stagger: .05 })
  .to('#loader', { yPercent: -100, duration: 1, ease: 'expo.inOut' }, '-=.2')
  .to('.hero-img', { opacity: 1, scale: 1, duration: 2.4, ease: 'expo.out' }, '-=.6')
  .to('.mega .c', { yPercent: 0, rotateZ: 0, opacity: 1, duration: 1.3, stagger: .07, ease: 'expo.out' }, '-=1.8')
  .to('.kicker .ln>span', { yPercent: 0, duration: 1.1, stagger: .15, ease: 'expo.out' }, '-=.9')
  .to(['.sub', '.scroll-ind', '.hero .label', '.nav'], { opacity: 1, duration: 1.2, stagger: .08 }, '-=.8')
  .set('#loader', { display: 'none' });

/* shooting stars + label decode */
if (!reduce) {
  const sh = $('.shoot') || document.body.appendChild(Object.assign(document.createElement('div'), { className: 'shoot' }));
  (function fire() { gsap.delayedCall(gsap.utils.random(2, 5), () => { const y = gsap.utils.random(5, 60); gsap.set(sh, { x: innerWidth * gsap.utils.random(.4, 1.0), y: innerHeight * y / 100, rotate: 28, opacity: 1 });
    gsap.to(sh, { x: '-=' + innerWidth * .6, y: '+=' + innerHeight * .32, opacity: 0, duration: .9, ease: 'power2.in', onComplete: fire }); }); })();
  const G = '▒░█▓<>/\\+*#', scr = el => { const t = el.dataset.t || (el.dataset.t = el.textContent), o = { p: 0 };
    gsap.to(o, { p: 1, duration: 1.1, ease: 'none', onUpdate: () => { el.textContent = [...t].map((c, i) => i < o.p * t.length || c === ' ' ? c : G[Math.floor(Math.random() * G.length)]).join(''); } }); };
  addEventListener('load', () => $$('.label').forEach(l => ScrollTrigger.create({ trigger: l, start: 'top 90%', once: true, onEnter: () => scr(l) })));
}

/* ---------- 3. CURSOR + MAGNETIC ---------- */
if (matchMedia('(hover:hover) and (min-width:901px)').matches) {
  const qx = gsap.quickTo('#cur-ring', 'x', { duration: .5, ease: 'power3' }), qy = gsap.quickTo('#cur-ring', 'y', { duration: .5, ease: 'power3' });
  const dx = gsap.quickTo('#cur-dot', 'x', { duration: .08 }), dy = gsap.quickTo('#cur-dot', 'y', { duration: .08 });
  addEventListener('pointermove', e => { qx(e.clientX); qy(e.clientY); dx(e.clientX); dy(e.clientY); });
  $$('a,.art,.win').forEach(el => {
    el.addEventListener('pointerenter', () => gsap.to('#cur-ring', { scale: el.matches('.art,.win') ? 2.2 : 1.7, duration: .4 }));
    el.addEventListener('pointerleave', () => gsap.to('#cur-ring', { scale: 1, duration: .4 }));
  });
  $$('[data-mag]').forEach(el => {
    const s = el.matches('.cta') ? .35 : .25;
    el.addEventListener('pointermove', e => { const r = el.getBoundingClientRect(); gsap.to(el, { x: (e.clientX - r.left - r.width / 2) * s, y: (e.clientY - r.top - r.height / 2) * s, duration: .5, ease: 'power3' }); });
    el.addEventListener('pointerleave', () => gsap.to(el, { x: 0, y: 0, duration: 1, ease: 'elastic.out(1,.4)' }));
  });
  // hero title reacts to the cursor
  $$('.mega .c').forEach((c, i) => addEventListener('pointermove', e => {
    if (scrollY > innerHeight) return; const r = c.getBoundingClientRect(), d = Math.hypot(e.clientX - (r.left + r.width / 2), e.clientY - (r.top + r.height / 2));
    gsap.to(c, { y: -Math.max(0, 1 - d / 350) * 28, duration: .6, ease: 'power2.out', overwrite: 'auto' });
  }));
}

/* ---------- 4. SCROLL STORY ---------- */
function initScroll() {
  ScrollTrigger.create({ trigger: document.body, start: 0, end: 'max', onUpdate: s => { scrollP = s.progress; vel = gsap.utils.clamp(-60, 60, s.getVelocity() / 40); gsap.to(document.documentElement, { '--v': vel, duration: .3, overwrite: true }); gsap.set('#prog', { scaleX: s.progress }); } });

  // splits
  const st = $('#sigText'); st.innerHTML = st.textContent.split(' ').map(w => `<span class="w">${w}</span>`).join(' ');
  const hzText = (el, fn) => gsap.to(el, fn);

  // velocity skew: sections lean into the scroll
  if (!reduce) { const sk = gsap.quickTo('.sig-text,.ui-title,.arr-h,.marq', 'skewY', { duration: .6, ease: 'power3' }); gsap.ticker.add(() => sk(vel * -.08)); }
  if (reduce) { // calm, static version
    gsap.set(['.w', '.sig-sub', '.hz-copy', '.hz-b', '.kicker .ln>span', '.ui-title .ln>span', '.arr-h .ln>span'], { opacity: 1, yPercent: 0 });
    gsap.set('.sig-img', { clipPath: 'inset(0% 0% 0% 0% round 0px)' }); gsap.set('.hz-a', { display: 'none' });
    $('.intel').style.overflowX = 'auto'; planet.visible = true; planet.position.set(2.5, 0, -2); return;
  }

  // 01 hero: layered parallax out
  gsap.timeline({ scrollTrigger: { trigger: '#void', start: 'top top', end: 'bottom top', scrub: true } })
    .to('.hero-img', { yPercent: 18, scale: 1.15 }, 0).to('.mega', { yPercent: -30, scale: 1.12, opacity: 0 }, 0)
    .to('.hero-copy', { yPercent: -80, opacity: 0 }, 0).to('.hero-glow', { yPercent: 60, opacity: 0 }, 0);

  // 02 signal: the aperture opens, the earth rushes in
  gsap.timeline({ scrollTrigger: { trigger: '#signal', start: 'top top', end: '+=220%', pin: true, scrub: 1 } })
    .to('.sig-img', { clipPath: 'inset(0% 0% 0% 0% round 0px)', ease: 'power2.inOut', duration: 1 }, 0)
    .to('.sig-img img', { scale: 1, duration: 1.4, ease: 'none' }, 0)
    .to('.sig-shade', { opacity: 1, duration: .8 }, .3)
    .to('.w', { opacity: 1, y: 0, stagger: .08, duration: .3, ease: 'none' }, .5)
    .fromTo('.w', { y: 24 }, { y: 0, stagger: .08, duration: .3 }, .5)
    .to('.sig-sub', { opacity: 1, duration: .4 }, 1.3)
    .to('.sig-text', { scale: 1.08, duration: .6 }, 1.6).to('.sig-stage', { opacity: 0, duration: .4 }, 2.1);

  // 03 intelligence: horizontal journey, each panel its own entrance
  ScrollTrigger.matchMedia({
    '(min-width: 821px)': () => {
      const track = $('.track'), dist = () => track.scrollWidth - innerWidth;
      const h = gsap.to(track, { x: () => -dist(), ease: 'none', scrollTrigger: { trigger: '#intel', start: 'top top', end: () => '+=' + dist(), pin: true, scrub: 1, invalidateOnRefresh: true } });
      $$('.pnl').forEach((p, i) => {
        const ca = { containerAnimation: h, trigger: p, start: 'left 90%', end: 'right 10%', scrub: true };
        gsap.from($('.ghost', p), { x: 260, scrollTrigger: ca });
        gsap.from($('.art', p), { y: i % 2 ? -90 : 90, rotate: i === 0 ? -20 : 0, scale: .85, scrollTrigger: { ...ca, end: 'center center' } });
        gsap.from($('.art img', p), { xPercent: -12, scale: 1.25, scrollTrigger: ca });
        gsap.from($('.txt', p), { opacity: 0, x: 70, scrollTrigger: { ...ca, start: 'left 70%', end: 'left 25%' } });
      });
    },
    '(max-width: 820px)': () => $$('.pnl').forEach(p => gsap.from([$('.art', p), $('.txt', p)], { opacity: 0, y: 60, stagger: .15, scrollTrigger: { trigger: p, start: 'top 70%' } }))
  });

  // 04 interface: the real product emerges, scanned, with live callouts
  gsap.to('.ui-title .ln>span', { yPercent: 0, stagger: .15, duration: 1.2, ease: 'expo.out', scrollTrigger: { trigger: '.ui-title', start: 'top 80%' } });
  const win = $('#win');
  gsap.fromTo(win, { rotateX: 55, rotateZ: -6, y: 220, scale: .7, opacity: 0, transformPerspective: 1400, filter: 'blur(14px)' }, { rotateX: 0, rotateZ: 0, y: 0, scale: 1, opacity: 1, filter: 'blur(0px)', ease: 'none', scrollTrigger: { trigger: '#shot', start: 'top 100%', end: 'top 30%', scrub: 1 } });
  gsap.fromTo('.scan', { yPercent: -120 }, { yPercent: 520, duration: 2.6, ease: 'power1.inOut', repeat: -1, repeatDelay: 1.4, scrollTrigger: { trigger: '#shot', start: 'top 60%', toggleActions: 'play pause resume pause' } });
  gsap.from('.call', { scale: 0, opacity: 0, stagger: .25, ease: 'back.out(2)', duration: .7, scrollTrigger: { trigger: '#shot', start: 'top 35%' } });
  gsap.to('#shot', { yPercent: -6, ease: 'none', scrollTrigger: { trigger: '#shot', start: 'top bottom', end: 'bottom top', scrub: true } });
  win.addEventListener('pointermove', e => { const r = win.getBoundingClientRect(), px = (e.clientX - r.left) / r.width, py = (e.clientY - r.top) / r.height; gsap.to(win, { rotateY: (px - .5) * 10, rotateX: -(py - .5) * 8, duration: .6, overwrite: 'auto' }); win.style.setProperty('--gx', px * 100 + '%'); win.style.setProperty('--gy', py * 100 + '%'); });
  win.addEventListener('pointerleave', () => gsap.to(win, { rotateX: 0, rotateY: 0, duration: 1, ease: 'power3' }));

  // marquee reacts to scroll velocity and direction; the whole band whips on speed
  const mq = $('.marq-in'); let mx = 0;
  gsap.ticker.add(() => { mx -= 1.2 + vel * .35; mq.style.transform = `translateX(${(mx % (mq.scrollWidth / 2))}px)`; });

  // 05 horizon: a pinned journey through space, camera and planet scrubbed together
  planet.visible = true; gsap.set('.hz-big', { xPercent: -50, yPercent: -50, x: 0, y: 0 });
  const start = new THREE.Vector3(7, -2, -70), end = new THREE.Vector3(2.8, 0, -1);
  const place = () => {
    const k = gsap.parseEase('power2.inOut')(hz.v);
    planet.position.lerpVectors(start, end, k);
    planet.scale.setScalar(.5 + k * 1.1 + Math.pow(Math.max(0, hz.v - .85) / .15, 2) * 2.2);
    planet.visible = hz.v > 0.001 && hz.v < 0.995; ring.material.opacity = .9 * (1 - Math.max(0, hz.v - .9) * 10);
    $('#hzDist').textContent = (hz.v * 42.7).toFixed(1);
  };
  place();
  gsap.timeline({ scrollTrigger: { trigger: '#horizon', start: 'top top', end: '+=420%', pin: true, scrub: 1.2, onLeave: () => planet.visible = false, onEnterBack: place } })
    .to(hz, { v: 1, duration: 4, ease: 'none', onUpdate: place }, 0)
    .fromTo('.hz-a', { scale: .6, opacity: 0 }, { scale: 1, opacity: 1, duration: .6 }, 0)
    .to('.hz-a', { scale: 7, opacity: 0, duration: 1.2, ease: 'power3.in' }, .7)
    .fromTo('.hz-b', { scale: .4, opacity: 0 }, { scale: 1, opacity: 1, duration: .8 }, 1.3)
    .to('.hz-b', { yPercent: -260, opacity: 0, duration: 1 }, 2.4)
    .fromTo('#hz1', { y: 40, opacity: 0 }, { y: 0, opacity: 1, duration: .5 }, 1.9)
    .fromTo('#hz2', { y: 40, opacity: 0 }, { y: 0, opacity: 1, duration: .5 }, 2.3)
    .to('#hz1,#hz2', { opacity: 0, y: -30, duration: .4 }, 3.4)
    .to(camera, { fov: 85, duration: 1, ease: 'power2.in', onUpdate: () => camera.updateProjectionMatrix() }, 3)
    .to('.hz-stage', { background: 'radial-gradient(circle at 60% 50%, #fff, #8b5cf6 30%, #02030a 80%)', duration: .5 }, 3.5)
    .to('.hz-stage', { opacity: 0, duration: .5 }, 3.5)
    .set(camera, { fov: 55, onComplete: () => camera.updateProjectionMatrix() }, 4);

  // 06 arrival
  const ar = gsap.timeline({ scrollTrigger: { trigger: '#arrival', start: 'top 60%' } });
  ar.to('.arr-h .ln>span', { yPercent: 0, stagger: .15, duration: 1.3, ease: 'expo.out' })
    .from('.arr-p', { opacity: 0, y: 20, duration: 1 }, '-=.7').from('.cta', { opacity: 0, scale: .7, duration: 1.1, ease: 'elastic.out(1,.6)' }, '-=.7')
    .from('.stamp', { scale: 0, rotate: -180, opacity: 0, duration: 1.4, ease: 'expo.out' }, 0)
    .from('.arrival footer', { opacity: 0, duration: 1 }, '-=.4');
  $('#cta').addEventListener('click', e => { e.preventDefault(); gsap.timeline().to('#cta', { scale: .94, duration: .12 }).to('#cta', { scale: 1, duration: .6, ease: 'elastic.out(1,.4)' }); });
  $('.arrival footer span:last-child').addEventListener('click', () => goTo(0));
  startAutoScroll();
}

/* ---------- 5. NAV (smooth anchors) ---------- */
function goTo(y) { const o = { y: scrollY }; gsap.to(o, { y, duration: 2, ease: 'power3.inOut', onUpdate: () => scrollTo(0, o.y) }); }
$$('a[href^="#"]').forEach(a => a.addEventListener('click', e => {
  const id = a.getAttribute('href'); if (id.length < 2) return;
  e.preventDefault(); const el = $(id), sp = el.closest('.pin-spacer') || el;
  goTo(sp.getBoundingClientRect().top + scrollY);
}));
addEventListener('load', () => ScrollTrigger.refresh());
})();
