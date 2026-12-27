"""Страница «О нас» (/about_us).

В синей части баннера — прокручиваемая реклама товаров магазина (карусель)
и последний слайд «Здесь может быть ваша реклама». Карточки карусели и блока
«Часто покупаемые товары» ведут на страницу товара /product?id=N.
"""

from __future__ import annotations

import logging
from html import escape

from src import auth, db, templates
from src.platform import detect
from src.request import Request
from src.response import Response
from src.router import register

log = logging.getLogger("hawk.about_us")

PATH = "/about_us"

# Сколько товаров крутится в рекламе баннера (плюс слайд «ваша реклама»).
HERO_ADS_LIMIT = 4
HERO_ADS_INTERVAL_MS = 5000

_HERO_STYLE = """<style>
.hero-ads{position:absolute;right:56px;top:50%;transform:translateY(-50%);z-index:3;width:min(380px,34vw);
  color:#0f172a;font-family:inherit}
.hero-ads-label{display:flex;align-items:center;justify-content:space-between;margin-bottom:10px;color:#fff;
  font-size:11px;font-weight:800;letter-spacing:1px;text-transform:uppercase}
.hero-ads-label span{background:rgba(15,23,42,.72);padding:6px 10px;border-radius:4px}
.hero-ads-nav{display:flex;gap:6px}
.hero-ads-nav button{width:32px;height:32px;border-radius:4px;border:1px solid rgba(255,255,255,.45);background:rgba(15,23,42,.25);
  color:#fff;font-size:16px;font-weight:900;line-height:1;cursor:pointer;display:flex;align-items:center;justify-content:center}
.hero-ads-nav button:hover{background:rgba(15,23,42,.5)}
.hero-ads-nav button:focus-visible,.hero-ads-dots button:focus-visible{outline:2px solid #fff;outline-offset:2px}
.hero-ads-track{display:flex;overflow-x:auto;scroll-snap-type:x mandatory;scroll-behavior:smooth;border-radius:8px;
  scrollbar-width:none;box-shadow:0 18px 40px rgba(15,23,42,.35)}
.hero-ads-track::-webkit-scrollbar{display:none}
.hero-ad{flex:0 0 100%;scroll-snap-align:start;display:flex;flex-direction:column;background:#fff;text-decoration:none;color:inherit;min-width:0}
.hero-ad-img{position:relative;height:200px;background:#f1f5f9 center/contain no-repeat}
.hero-ad-badge{position:absolute;top:12px;left:12px;background:#ef4444;color:#fff;font-size:11px;font-weight:800;
  padding:4px 8px;border-radius:3px;letter-spacing:.3px}
.hero-ad-body{padding:14px 16px 16px;display:flex;flex-direction:column;gap:6px;min-height:132px}
.hero-ad-cat{font-size:10px;font-weight:800;color:#64748b;text-transform:uppercase;letter-spacing:.8px}
.hero-ad-name{font-size:15px;font-weight:800;line-height:1.25;color:#0f172a;display:-webkit-box;-webkit-line-clamp:2;
  -webkit-box-orient:vertical;overflow:hidden}
.hero-ad-row{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-top:auto}
.hero-ad-price{font-size:20px;font-weight:900;color:#0f172a}
.hero-ad-price small{font-size:13px;margin-left:2px}
.hero-ad-old{font-size:12px;color:#94a3b8;text-decoration:line-through;margin-left:8px;font-weight:600}
.hero-ad-more{font-size:11px;font-weight:800;color:#2563eb;text-transform:uppercase;letter-spacing:.5px;white-space:nowrap}
.hero-ad:hover .hero-ad-more{text-decoration:underline}
.hero-ad:focus-visible{outline:3px solid #fff;outline-offset:-3px}
.hero-ad.promo{background:linear-gradient(150deg,#0f172a 0%,#1e3a8a 100%);color:#fff;justify-content:center;
  padding:28px 24px;min-height:332px;gap:12px;border:2px dashed rgba(147,197,253,.6)}
.hero-ad.promo .promo-kicker{font-size:11px;font-weight:800;letter-spacing:1px;text-transform:uppercase;color:#93c5fd}
.hero-ad.promo .promo-title{font-size:24px;font-weight:900;line-height:1.15;text-transform:uppercase}
.hero-ad.promo .promo-text{font-size:13px;line-height:1.5;color:#cbd5e1}
.hero-ad.promo .promo-btn{align-self:flex-start;margin-top:6px;background:#2563eb;color:#fff;font-size:12px;font-weight:800;
  text-transform:uppercase;letter-spacing:.5px;padding:11px 16px;border-radius:4px}
.hero-ad.promo:hover .promo-btn{background:#1d4ed8}
.hero-ads-dots{display:flex;justify-content:center;gap:2px;margin-top:4px}
/* Кнопка — зона нажатия, точка рисуется ::before (мобильный шаблон задаёт кнопкам min-height:44px) */
.hero-ads .hero-ads-dots button{position:relative;width:16px;height:28px;min-height:28px;min-width:0;padding:0;border:none;
  background:none;cursor:pointer;transition:width .2s}
.hero-ads .hero-ads-dots button::before{content:'';position:absolute;left:4px;right:4px;top:10px;height:8px;border-radius:4px;
  background:rgba(255,255,255,.45);transition:background .2s}
.hero-ads .hero-ads-dots button[aria-current="true"]{width:30px}
.hero-ads .hero-ads-dots button[aria-current="true"]::before{background:#fff}
@media (max-width:1180px){
  .hero-section{height:auto;min-height:480px;flex-direction:column;align-items:stretch;justify-content:center;gap:28px;padding-top:40px;padding-bottom:40px}
  .hero-ads{position:relative;right:auto;top:auto;transform:none;width:min(420px,100%);align-self:flex-end}
}
@media (max-width:900px){
  .hero-section{min-height:0;gap:22px}
  .hero-ads{width:100%;max-width:460px;align-self:center}
  .hero-ad-img{height:180px}
}
@media (prefers-reduced-motion:reduce){.hero-ads-track{scroll-behavior:auto}.hero-ads-dots button{transition:none}}
/* Карточки «Часто покупаемые товары» — ссылки на страницу товара */
a.small-card{text-decoration:none;color:inherit;transition:transform .15s,box-shadow .15s}
a.small-card:hover{transform:translateY(-2px);box-shadow:0 8px 20px rgba(0,0,0,.35)}
a.small-card:focus-visible{outline:3px solid #60a5fa;outline-offset:2px}
</style>"""

_HERO_SCRIPT = """<script>
(() => {
  const root = document.getElementById('hero-ads');
  if (!root) return;
  const track = root.querySelector('.hero-ads-track');
  const slides = [...track.children];
  const dots = [...root.querySelectorAll('.hero-ads-dots button')];
  let index = 0, timer = null, paused = false;
  const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const mark = i => dots.forEach((d, k) => d.setAttribute('aria-current', String(k === i)));
  const go = i => {
    index = (i + slides.length) % slides.length;
    track.scrollTo({ left: slides[index].offsetLeft - track.offsetLeft, behavior: reduce ? 'auto' : 'smooth' });
    mark(index);
  };
  const start = () => { stop(); if (!reduce && !paused) timer = setInterval(() => go(index + 1), __INTERVAL__); };
  const stop = () => { clearInterval(timer); timer = null; };
  root.querySelector('.hero-ads-prev').addEventListener('click', () => { go(index - 1); start(); });
  root.querySelector('.hero-ads-next').addEventListener('click', () => { go(index + 1); start(); });
  dots.forEach((d, k) => d.addEventListener('click', () => { go(k); start(); }));
  // Свайп/прокрутка вручную — синхронизируем точки
  let raf;
  track.addEventListener('scroll', () => {
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(() => {
      const i = Math.round(track.scrollLeft / track.clientWidth);
      if (i !== index) { index = i; mark(i); }
    });
  });
  const pause = () => { paused = true; stop(); };
  const resume = () => { paused = false; start(); };
  root.addEventListener('mouseenter', pause);
  root.addEventListener('mouseleave', resume);
  root.addEventListener('focusin', pause);
  root.addEventListener('focusout', e => { if (!root.contains(e.relatedTarget)) resume(); });
  track.addEventListener('touchstart', pause, { passive: true });
  track.addEventListener('touchend', () => setTimeout(resume, 4000), { passive: true });
  document.addEventListener('visibilitychange', () => document.hidden ? stop() : start());
  start();
})();
</script>""".replace("__INTERVAL__", str(HERO_ADS_INTERVAL_MS))


def _money(amount) -> str:
    return f"{int(amount):,}".replace(",", " ")


def _promo_target(user: dict | None) -> tuple[str, str]:
    """Куда ведёт «Разместить рекламу»: продавцу — создание товара, остальным — регистрация продавца."""
    if user is None:
        return "/login", "Войти и разместить"
    account = db.get_account_full(user["username"])
    if db.can_sell(account):
        return "/product/create", "Разместить товар"
    return "/seller_register", "Стать продавцом"


def render_hero_ads(products: list[dict], user: dict | None) -> str:
    """Карусель рекламы товаров в синей части баннера + слайд «ваша реклама»."""
    slides: list[str] = []
    for p in products:
        pid = int(p["id"])
        name = escape(p["name"])
        badge = f'<span class="hero-ad-badge">{escape(p["discount"])}</span>' if p.get("discount") else ""
        old = (f'<span class="hero-ad-old">{_money(p["old_price"])} $</span>' if p.get("old_price") else "")
        slides.append(f"""<a class="hero-ad" href="/product?id={pid}" aria-label="{name} — открыть страницу товара">
<div class="hero-ad-img" style="background-image:url('{escape(p["image"])}');">{badge}</div>
<div class="hero-ad-body">
<div class="hero-ad-cat">{escape(p.get("category") or "")}</div>
<div class="hero-ad-name">{name}</div>
<div class="hero-ad-row"><div><span class="hero-ad-price">{_money(p["price"])}<small>$</small></span>{old}</div>
<span class="hero-ad-more">Подробнее →</span></div>
</div>
</a>""")
    href, cta = _promo_target(user)
    slides.append(f"""<a class="hero-ad promo" href="{href}">
<div class="promo-kicker">Реклама на HAWK</div>
<div class="promo-title">Здесь может быть ваша реклама</div>
<div class="promo-text">Покажите свой товар тысячам покупателей прямо на главной странице. Продавцы HAWK могут разместить товар в этом блоке.</div>
<span class="promo-btn">{cta}</span>
</a>""")
    dots = "".join(
        f'<button type="button" aria-label="Слайд {i + 1} из {len(slides)}" aria-current="{"true" if i == 0 else "false"}"></button>'
        for i in range(len(slides)))
    return f"""{_HERO_STYLE}
<aside class="hero-ads" id="hero-ads" aria-roledescription="карусель" aria-label="Реклама товаров">
<div class="hero-ads-label"><span>Рекомендуем</span>
<div class="hero-ads-nav"><button type="button" class="hero-ads-prev" aria-label="Предыдущий товар">‹</button>
<button type="button" class="hero-ads-next" aria-label="Следующий товар">›</button></div></div>
<div class="hero-ads-track">{"".join(slides)}</div>
<div class="hero-ads-dots">{dots}</div>
</aside>
{_HERO_SCRIPT}"""


def _ad_products() -> list[dict]:
    """Товары для рекламы: сначала в наличии, со скидкой и хиты."""
    products = db.get_products(limit=100)
    products.sort(key=lambda p: (not p.get("in_stock"), not p.get("discount"), not p.get("is_hit"), p["id"]))
    return products[:HERO_ADS_LIMIT]


def handler(request: Request) -> Response:
    platform = detect(request)
    user = auth.get_current_user(request)
    try:
        products = db.get_products(limit=4)
        products_html = templates.render_products(products)
        body = templates.render(
            "about_us",
            platform,
            {"PRODUCTS": products_html, "HERO_ADS": render_hero_ads(_ad_products(), user)},
        )
    except templates.TemplateNotFound as exc:
        log.error("Не найден шаблон: %s", exc)
        return Response.not_found("about_us.html не найден")
    return Response.html(body)


register(PATH, handler)
