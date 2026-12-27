"""Карточка товара (/product?id=N) на основе шаблона forum_item.html.

Открывается вторым нажатием на товар в магазине. Показывает галерею, цену,
остаток, продавца и описание; кнопки корзины работают без перезагрузки.
Модератор видит здесь кнопку «Удалить товар» (POST /product/remove).

Справа — обсуждение товара; та же ветка открывается из форума (/forum).
POST /product/comment          — добавить комментарий (product_id, text)
POST /product/comment/delete   — скрыть комментарий (автор или модератор)
POST /product/like             — лайк товара (product_id, like=1|0)
POST /forum/moderate           — модератор: pin / unpin / close / open обсуждения
POST /product/comment/ban      — модератор: удалить комментарий и заблокировать автора (reason, purge=1)
"""

from __future__ import annotations

import json
import logging
from html import escape
from urllib.parse import parse_qs, quote

from src import auth, db, errors, templates
from src.platform import detect
from src.request import Request
from src.response import Response
from src.router import register

log = logging.getLogger("hawk.product")

PATH = "/product"
PATH_REMOVE = "/product/remove"
PATH_COMMENT = "/product/comment"
PATH_COMMENT_DELETE = "/product/comment/delete"
PATH_LIKE = "/product/like"
PATH_FORUM_MODERATE = "/forum/moderate"
PATH_COMMENT_BAN = "/product/comment/ban"

_STYLE = """<style>
.item-gallery-main{background-size:contain;background-repeat:no-repeat;background-color:#f1f5f9}
.item-gallery-thumbs:empty{display:none}
.price-actions .cart-slot{display:flex;min-width:220px;height:44px}
.price-actions .cart-slot > form,.price-actions .cart-slot .qty-control{width:100%;height:100%;margin:0}
.price-actions .cart-slot .btn-cart{width:100%;height:100%;border:none;border-radius:4px;background:#10b981;color:#fff;
  font-size:12px;font-weight:800;text-transform:uppercase;letter-spacing:1px;cursor:pointer;display:inline-flex;
  align-items:center;justify-content:center;gap:8px}
.price-actions .cart-slot .btn-cart:hover{background:#059669}
.price-actions .cart-slot .btn-cart:disabled{background:#cbd5e1;color:#475569;cursor:not-allowed}
.price-actions .cart-slot .btn-cart svg{width:16px;height:16px;fill:currentColor}
.price-actions .qty-control{display:flex;align-items:center;gap:8px}
.price-actions .qty-control form{margin:0;flex:0 0 44px;height:100%}
.price-actions .qty-value-market{flex:1;text-align:center;font-size:18px;font-weight:900;color:#0f172a}
.price-actions .cart-slot.busy{opacity:.6;pointer-events:none}
.stock-left{font-size:12px;font-weight:700;color:#475569;margin-top:8px}
.stock-left.low{color:#b45309}.stock-left.out{color:#dc2626}
.product-banner{margin-bottom:18px;padding:12px 14px;border-radius:6px;font-size:13px;font-weight:600;line-height:1.5}
.product-banner.removed{background:#fef2f2;border:1px solid #fecaca;color:#7f1d1d}
.product-toast{position:fixed;left:50%;bottom:24px;transform:translateX(-50%) translateY(20px);opacity:0;
  background:#0f172a;color:#fff;padding:10px 16px;border-radius:6px;font-size:13px;font-weight:600;
  transition:all .2s;pointer-events:none;z-index:50}
.product-toast.show{opacity:1;transform:translateX(-50%) translateY(0)}
.mod-box{margin-top:24px;border:1px solid #fecaca;background:#fff7f7;border-radius:6px;padding:14px 16px}
.mod-box .section-title{border-bottom-color:#fecaca}
.mod-box form{display:flex;flex-direction:column;gap:8px}
.mod-box textarea{width:100%;resize:vertical;font:inherit;font-size:13px;padding:8px 10px;border:1px solid #fca5a5;border-radius:4px}
.mod-box textarea:focus{outline:2px solid #dc2626;outline-offset:0}
.mod-box .btn-danger{align-self:flex-end;background:#dc2626;color:#fff;border:none}
.mod-box .btn-danger:hover{background:#b91c1c}
.comments-empty{color:#94a3b8;font-size:13px;line-height:1.6;text-align:center;padding:30px 10px}
.reply-input:disabled{background:#f1f5f9;cursor:not-allowed}
.comments-list{max-height:640px}
.comment-avatar{display:flex;align-items:center;justify-content:center;font-weight:900;font-size:14px;color:#fff;background-color:#64748b}
.comment-avatar.seller{background-color:#2563eb}.comment-avatar.mod{background-color:#dc2626}.comment-avatar.me{background-color:#0f172a}
.comment-tag.seller{background:#2563eb}.comment-tag.mod{background:#dc2626}.comment-tag.me{background:#475569}
.comment-content{min-width:0}
.comment-text{white-space:pre-wrap;overflow-wrap:anywhere}
.comment-bottom{display:flex;align-items:center;gap:12px}
.comment-delete{background:none;border:none;padding:0;font:inherit;font-size:11px;color:#94a3b8;cursor:pointer;text-decoration:underline}
.comment-delete:hover{color:#dc2626}
.comment-item.fresh{animation:fresh 1.2s ease}
@keyframes fresh{from{background:#eff6ff}to{background:transparent}}
.reply-box form{flex:1;display:flex;gap:10px;align-items:flex-end;margin:0}
.reply-box textarea.reply-input{resize:none;min-height:42px;max-height:160px;line-height:1.4}
.reply-send{flex-shrink:0;height:42px;padding:0 16px;border:none;border-radius:4px;background:#2563eb;color:#fff;
  font-size:12px;font-weight:800;text-transform:uppercase;letter-spacing:.5px;cursor:pointer}
.reply-send:hover{background:#1d4ed8}.reply-send:disabled{background:#94a3b8;cursor:not-allowed}
.reply-note{flex:1;font-size:13px;color:#64748b}.reply-note a{color:#2563eb;font-weight:700}
.reply-error{color:#dc2626;font-size:12px;padding:0 25px 10px;background:#f8fafc;display:none}
.reply-error.show{display:block}
.topic-flags{display:flex;gap:6px;align-items:center}
.topic-flag{font-size:10px;font-weight:800;text-transform:uppercase;letter-spacing:.4px;padding:3px 7px;border-radius:3px;background:#e2e8f0;color:#334155}
.topic-flag.closed{background:#fee2e2;color:#991b1b}.topic-flag.pinned{background:#dbeafe;color:#1e40af}
.like-btn{display:inline-flex;align-items:center;gap:6px;background:#fff;border:1px solid #cbd5e1;border-radius:4px;
  padding:8px 12px;font:inherit;font-size:12px;font-weight:800;color:#475569;cursor:pointer}
.like-btn svg{width:16px;height:16px;fill:currentColor}
.like-btn:hover{border-color:#2563eb;color:#2563eb}
.like-btn.active{background:#eff6ff;border-color:#2563eb;color:#2563eb}
.footer-actions{display:flex;gap:8px;flex-wrap:wrap}
.mod-box .mod-row{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px}
.mod-box .mod-row form{flex-direction:row}
.mod-box .btn-mod{background:#fff;border:1px solid #cbd5e1;color:#334155;padding:8px 12px;border-radius:4px;font-size:11px;
  font-weight:800;text-transform:uppercase;letter-spacing:.4px;cursor:pointer}
.mod-box .btn-mod:hover{border-color:#2563eb;color:#2563eb}
.author-avatar{flex-shrink:0}
.comment-avatar.has-photo{background-size:cover;background-position:center;color:transparent}
.comment-tag.banned{background:#7f1d1d}
.comment-ban{background:none;border:none;padding:0;font:inherit;font-size:11px;font-weight:700;color:#b91c1c;cursor:pointer;text-decoration:underline}
.comment-ban:hover{color:#7f1d1d}
.ban-form{display:none;margin-top:10px;padding:10px 12px;border:1px solid #fecaca;background:#fff7f7;border-radius:6px;flex-direction:column;gap:8px}
.ban-form.open{display:flex}
.ban-form-title{font-size:11px;font-weight:800;color:#7f1d1d;text-transform:uppercase;letter-spacing:.4px}
.ban-form textarea{width:100%;resize:vertical;font:inherit;font-size:13px;padding:8px 10px;border:1px solid #fca5a5;border-radius:4px;background:#fff}
.ban-form textarea:focus{outline:2px solid #dc2626;outline-offset:0}
.ban-form label.ban-purge{display:flex;align-items:center;gap:6px;font-size:12px;color:#475569}
.ban-form-actions{display:flex;gap:8px;justify-content:flex-end;flex-wrap:wrap}
.ban-form-actions button{border-radius:4px;padding:8px 12px;font:inherit;font-size:11px;font-weight:800;text-transform:uppercase;letter-spacing:.4px;cursor:pointer}
.ban-form .ban-cancel{background:#fff;border:1px solid #cbd5e1;color:#334155}
.ban-form .ban-submit{background:#dc2626;border:1px solid #dc2626;color:#fff}
.ban-form .ban-submit:hover{background:#b91c1c}
.ban-form .ban-submit:disabled{background:#94a3b8;border-color:#94a3b8;cursor:not-allowed}
.ban-form-error{font-size:12px;color:#dc2626;display:none}.ban-form-error.show{display:block}
@media (max-width:640px){.price-actions{width:100%}.price-actions .cart-slot{min-width:0;width:100%}
  .author-actions{display:none}}
</style>"""

_SCRIPT = """<script>
(() => {
  // Галерея
  const main = document.getElementById('gallery-main');
  document.querySelectorAll('.item-thumb').forEach(thumb => {
    thumb.addEventListener('click', () => {
      document.querySelectorAll('.item-thumb').forEach(t => t.classList.remove('active'));
      thumb.classList.add('active');
      main.style.backgroundImage = `url('${thumb.dataset.img}')`;
    });
  });
  // Корзина без перезагрузки (те же /cart/add и /cart/remove, что в магазине)
  const toast = document.createElement('div');
  toast.className = 'product-toast';
  toast.setAttribute('role', 'status');
  document.body.appendChild(toast);
  let timer;
  const show = text => { toast.textContent = text; toast.classList.add('show');
    clearTimeout(timer); timer = setTimeout(() => toast.classList.remove('show'), 2500); };
  document.addEventListener('submit', async e => {
    const form = e.target.closest('.cart-form');
    if (!form) return;
    e.preventDefault();
    const slot = form.closest('.cart-slot');
    if (slot.classList.contains('busy')) return;
    slot.classList.add('busy');
    try {
      const res = await fetch(form.action, { method: 'POST', credentials: 'same-origin',
        headers: { 'Accept': 'application/json', 'Content-Type': 'application/x-www-form-urlencoded' },
        body: new URLSearchParams(new FormData(form)) });
      if (res.status === 401) { location.href = '/login'; return; }
      const data = await res.json();
      const tpl = document.createElement('template');
      tpl.innerHTML = data.slot_html.trim();
      slot.replaceWith(tpl.content.firstElementChild);
      if (data.message) show(data.message);
      else if (form.action.endsWith('/cart/add')) show('Добавлено в корзину');
    } catch (err) { slot.classList.remove('busy'); form.submit(); }
  });
  const mod = document.getElementById('mod-remove');
  if (mod) mod.addEventListener('submit', e => {
    if (!confirm('Удалить товар из магазина? Он пропадёт из каталога и корзин покупателей.')) e.preventDefault();
  });

  // Время комментариев — в часовом поясе браузера
  const localTime = root => root.querySelectorAll('[data-time]').forEach(el => {
    const d = new Date(el.dataset.time);
    if (!isNaN(d)) el.textContent = d.toLocaleString('ru-RU', {day:'2-digit', month:'2-digit',
      year:'numeric', hour:'2-digit', minute:'2-digit'});
  });
  localTime(document);

  const post = async (url, data) => {
    const res = await fetch(url, { method: 'POST', credentials: 'same-origin',
      headers: { 'Accept': 'application/json', 'Content-Type': 'application/x-www-form-urlencoded' },
      body: new URLSearchParams(data) });
    if (res.status === 401) { location.href = '/login'; throw new Error('login'); }
    const json = await res.json().catch(() => null);
    if (!json) throw new Error('Ошибка сервера');
    return json;
  };
  const list = document.getElementById('comments-list');
  const counter = document.getElementById('comments-count');
  const errorBox = document.getElementById('reply-error');
  const showError = text => { errorBox.textContent = text; errorBox.classList.toggle('show', !!text); };

  // Новый комментарий
  const form = document.getElementById('reply-form');
  if (form) {
    const input = form.querySelector('textarea');
    const send = form.querySelector('button');
    const grow = () => { input.style.height = 'auto'; input.style.height = Math.min(input.scrollHeight, 160) + 'px'; };
    input.addEventListener('input', () => { grow(); showError(''); });
    input.addEventListener('keydown', e => {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); }
    });
    form.addEventListener('submit', async e => {
      e.preventDefault();
      if (!input.value.trim() || send.disabled) return;
      send.disabled = true;
      try {
        const data = await post(form.action, new FormData(form));
        if (!data.ok) { showError(data.error || 'Не удалось отправить'); return; }
        const empty = list.querySelector('.comments-empty');
        if (empty) empty.remove();
        const tpl = document.createElement('template');
        tpl.innerHTML = data.html.trim();
        const item = tpl.content.firstElementChild;
        list.appendChild(item);
        localTime(item);
        counter.textContent = data.count;
        input.value = ''; grow();
        list.scrollTop = list.scrollHeight;
        item.scrollIntoView({ block: 'nearest' });
      } catch (err) { if (err.message !== 'login') showError('Нет связи с сервером — попробуйте ещё раз'); }
      finally { send.disabled = false; }
    });
  }

  // Удаление комментария
  list.addEventListener('click', async e => {
    const btn = e.target.closest('.comment-delete');
    if (!btn || !confirm('Удалить комментарий?')) return;
    try {
      const data = await post('/product/comment/delete', { comment_id: btn.dataset.id });
      if (!data.ok) { show(data.error || 'Не удалось удалить'); return; }
      btn.closest('.comment-item').remove();
      counter.textContent = data.count;
      if (!list.querySelector('.comment-item'))
        list.innerHTML = '<div class="comments-empty">Комментариев пока нет.</div>';
    } catch (err) { if (err.message !== 'login') show('Нет связи с сервером'); }
  });

  // Модератор: удалить комментарий и забанить автора
  const closeBan = f => { f.classList.remove('open');
    const b = list.querySelector(`.comment-ban[aria-controls="${f.id}"]`); if (b) b.setAttribute('aria-expanded', 'false'); };
  list.addEventListener('click', e => {
    const btn = e.target.closest('.comment-ban');
    if (btn) {
      const f = document.getElementById(btn.getAttribute('aria-controls'));
      const open = !f.classList.contains('open');
      list.querySelectorAll('.ban-form.open').forEach(closeBan);
      if (open) { f.classList.add('open'); btn.setAttribute('aria-expanded', 'true'); f.querySelector('textarea').focus(); }
      return;
    }
    const cancel = e.target.closest('.ban-cancel');
    if (cancel) closeBan(cancel.closest('.ban-form'));
  });
  list.addEventListener('submit', async e => {
    const f = e.target.closest('.ban-form');
    if (!f) return;
    e.preventDefault();
    const err = f.querySelector('.ban-form-error');
    const submit = f.querySelector('.ban-submit');
    const reason = f.querySelector('textarea').value.trim();
    if (!reason) { err.textContent = 'Укажите причину блокировки'; err.classList.add('show'); return; }
    submit.disabled = true;
    try {
      const data = await post(f.action, new FormData(f));
      if (!data.ok) { err.textContent = data.error || 'Не удалось заблокировать'; err.classList.add('show'); return; }
      (data.removed || []).forEach(id => { const el = document.getElementById('comment-' + id); if (el) el.remove(); });
      list.querySelectorAll(`.comment-item[data-author="${CSS.escape(data.username)}"]`).forEach(item => {
        const b = item.querySelector('.comment-ban'); if (b) b.remove();
        const bf = item.querySelector('.ban-form'); if (bf) bf.remove();
        const top = item.querySelector('.comment-top');
        if (top && !top.querySelector('.comment-tag.banned'))
          top.insertAdjacentHTML('beforeend', '<span class="comment-tag banned">Заблокирован</span>');
      });
      counter.textContent = data.count;
      if (!list.querySelector('.comment-item'))
        list.innerHTML = '<div class="comments-empty">Комментариев пока нет.</div>';
      show(data.message || 'Пользователь заблокирован');
    } catch (x) { if (x.message !== 'login') { err.textContent = 'Нет связи с сервером'; err.classList.add('show'); } }
    finally { submit.disabled = false; }
  });

  // Лайк
  const like = document.getElementById('like-btn');
  if (like) like.addEventListener('click', async () => {
    const want = like.getAttribute('aria-pressed') !== 'true';
    try {
      const data = await post('/product/like', { product_id: like.dataset.id, like: want ? '1' : '0' });
      if (!data.ok) { show(data.error || 'Ошибка'); return; }
      like.classList.toggle('active', data.liked);
      like.setAttribute('aria-pressed', String(data.liked));
      like.querySelector('span').textContent = data.likes;
    } catch (err) {}
  });

  if (location.hash === '#comments') {
    const panel = document.getElementById('comments');
    if (panel) panel.scrollIntoView({ block: 'start' });
    if (form) form.querySelector('textarea').focus({ preventScroll: true });
  }
})();
</script>"""


def _money(amount) -> str:
    return f"{int(amount):,}".replace(",", " ")


def _date(iso: str | None) -> str:
    if not iso:
        return "—"
    try:
        y, m, d = iso.split("T")[0].split("-")
        return f"{d}.{m}.{y}"
    except ValueError:
        return iso


def _seller_block(product: dict) -> str:
    seller = product.get("seller") or ""
    account = db.get_account_full(seller) if seller else None
    if not seller:
        name, line1, line2, avatar = "HAWK Corporation", "Официальный магазин", "Производитель", "HW"
    elif account is None:
        name, line1, line2, avatar = seller, "Продавец", "Аккаунт удалён", seller[:2]
    else:
        kind = account.get("account_type") or "person"
        name = account.get("company_name") if kind == "ooo" and account.get("company_name") \
            else account.get("display_name") or seller
        line1 = db.ACCOUNT_TYPES.get(kind, "Продавец")
        line2 = "Проверенный продавец" if db.can_sell(account) else "Продавец"
        avatar = name[:2]
    letters = escape(avatar.upper())
    return f"""<div class="author-block">
<div class="author-avatar" style="background-image:none;display:flex;align-items:center;justify-content:center;font-weight:900;font-size:22px;color:#fff;background-color:#334155;">{letters}</div>
<div class="author-info">
<div class="author-name">{escape(name)}</div>
<div class="author-role-line1">{escape(line1)}</div>
<div class="author-role-line2">{escape(line2)}</div>
</div>
<div class="author-actions"><span>Продавец</span></div>
</div>"""


def _gallery(product: dict) -> str:
    images = [db.product_image_url(i) for i in db.get_product_photos(product["id"])]
    if not images and product.get("image"):
        images = [product["image"]]
    main = escape(images[0]) if images else ""
    thumbs = ""
    if len(images) > 1:
        thumbs = "".join(
            f'<div class="item-thumb{" active" if n == 0 else ""}" data-img="{escape(url)}" '
            f'style="background-image:url(\'{escape(url)}\')" role="button" tabindex="0" '
            f'aria-label="Фото {n + 1}"></div>'
            for n, url in enumerate(images))
    return (f'<div class="item-gallery"><div class="item-gallery-main" id="gallery-main" '
            f'style="background-image:url(\'{main}\')" role="img" aria-label="{escape(product["name"])}"></div>'
            f'<div class="item-gallery-thumbs">{thumbs}</div></div>')


def _tag(product: dict) -> str:
    if not product.get("in_stock") or product.get("status") != "published":
        return '<span class="item-tag closed">Нет в наличии</span>'
    if product.get("discount"):
        return f'<span class="item-tag hot">Скидка {escape(product["discount"].lstrip("-"))}</span>'
    if product.get("is_hit"):
        return '<span class="item-tag hot">Хит</span>'
    return '<span class="item-tag new">В продаже</span>'


def _stock_line(product: dict) -> str:
    if not product.get("in_stock") or product.get("status") != "published":
        return '<div class="stock-left out">Нет в наличии</div>'
    left = int(product.get("limit_qty") or 0)
    if not left:
        return '<div class="stock-left">В наличии</div>'
    cls = " low" if left <= 3 else ""
    return f'<div class="stock-left{cls}">Осталось: {left} шт.</div>'


def _tagline(product: dict) -> str:
    """Краткое описание жирным — если полное описание не начинается с него же."""
    tagline = (product.get("tagline") or "").strip()
    if not tagline or (product.get("description") or "").strip().startswith(tagline.rstrip(".")):
        return ""
    return f"<p><strong>{escape(tagline)}</strong></p>"


def _description(text: str) -> str:
    paragraphs = [p.strip() for p in (text or "").split("\n") if p.strip()]
    if not paragraphs:
        return "<p>Описание скоро появится.</p>"
    return "".join(f"<p>{escape(p)}</p>" for p in paragraphs)


def _initials(name: str) -> str:
    parts = [w for w in (name or "?").replace("_", " ").split() if w]
    letters = (parts[0][0] + (parts[1][0] if len(parts) > 1 else parts[0][1:2])) if parts else "?"
    return escape(letters.upper())


def render_comment(comment: dict, product: dict, viewer: str | None) -> str:
    """Один комментарий (для страницы и для ответа на fetch)."""
    author = comment["username"]
    if db.is_moderator(author):
        role, tag = "mod", "Модератор"
    elif author == (product.get("seller") or None):
        role, tag = "seller", "Продавец"
    elif author == viewer:
        role, tag = "me", "Вы"
    else:
        role, tag = "", ""
    tag_html = f'<span class="comment-tag {role}">{tag}</span>' if tag else ""
    if role == "seller" and author == viewer:
        tag_html += '<span class="comment-tag me">Вы</span>'
    viewer_is_mod = db.is_moderator(viewer)
    if viewer_is_mod and comment.get("banned"):
        tag_html += '<span class="comment-tag banned">Заблокирован</span>'
    can_delete = viewer and (viewer == author or viewer_is_mod)
    delete = (f'<button type="button" class="comment-delete" data-id="{comment["id"]}">Удалить</button>'
              if can_delete else "")
    name = comment.get("display_name") or author
    # Модератор: удалить комментарий и заблокировать автора с причиной.
    ban, ban_form = "", ""
    if viewer_is_mod and author != viewer and not db.is_moderator(author) and not comment.get("banned"):
        cid = comment["id"]
        ban = (f'<button type="button" class="comment-ban" data-id="{cid}" aria-expanded="false" '
               f'aria-controls="ban-form-{cid}">Удалить и забанить</button>')
        ban_form = f"""<form class="ban-form" id="ban-form-{cid}" method="POST" action="{PATH_COMMENT_BAN}">
<input type="hidden" name="comment_id" value="{cid}">
<label class="ban-form-title" for="ban-reason-{cid}">Причина блокировки {escape(name)} (увидит пользователь)</label>
<textarea id="ban-reason-{cid}" name="reason" rows="2" maxlength="{db.BAN_REASON_MAX_LEN}" required
  placeholder="Например: оскорбления, спам, мошенничество"></textarea>
<label class="ban-purge"><input type="checkbox" name="purge" value="1"> Скрыть все комментарии пользователя</label>
<div class="ban-form-error" role="alert"></div>
<div class="ban-form-actions"><button type="button" class="ban-cancel">Отмена</button><button type="submit" class="ban-submit">Удалить и забанить</button></div>
</form>"""
    if comment.get("avatar"):
        url = f"/profile/avatar?u={quote(author)}&v={quote(comment.get('avatar_v') or '')}"
        avatar = (f'<div class="comment-avatar {role} has-photo" aria-hidden="true" '
                  f'style="background-image:url(\'{escape(url)}\');">{_initials(name)}</div>')
    else:
        avatar = f'<div class="comment-avatar {role}" aria-hidden="true">{_initials(name)}</div>'
    return f"""<div class="comment-item" id="comment-{comment['id']}" data-author="{escape(author)}">
{avatar}
<div class="comment-content">
<div class="comment-top"><span class="comment-author">{escape(name)}</span>{tag_html}</div>
<div class="comment-text">{escape(comment["text"])}</div>
<div class="comment-bottom"><span class="comment-date" data-time="{escape(comment["created_at"])}">{_date(comment["created_at"])}</span>{delete}{ban}</div>
{ban_form}
</div>
</div>"""


def _comments_panel(product: dict, user: dict | None) -> str:
    viewer = user["username"] if user else None
    comments = db.get_comments(int(product["id"]))
    items = "".join(render_comment(c, product, viewer) for c in comments) or \
        '<div class="comments-empty">Комментариев пока нет.<br>Задайте вопрос продавцу или поделитесь впечатлением.</div>'
    closed = bool(product.get("forum_closed"))
    flags = ""
    if product.get("forum_pinned"):
        flags += '<span class="topic-flag pinned">Закреплено</span>'
    if closed:
        flags += '<span class="topic-flag closed">Закрыто</span>'
    if product.get("status") != "published":
        reply = '<div class="reply-note">Товар снят с продажи — обсуждение закрыто.</div>'
    elif not user:
        reply = '<div class="reply-note"><a href="/login">Войдите</a>, чтобы участвовать в обсуждении.</div>'
    elif closed and not db.is_moderator(viewer):
        reply = '<div class="reply-note">Модератор закрыл обсуждение этого товара.</div>'
    else:
        reply = f"""<form id="reply-form" method="POST" action="{PATH_COMMENT}">
<input type="hidden" name="product_id" value="{product['id']}">
<textarea class="reply-input" name="text" rows="1" maxlength="{db.COMMENT_MAX_LEN}" required
  placeholder="Написать комментарий… (Enter — отправить)" aria-label="Комментарий"></textarea>
<button type="submit" class="reply-send">Отправить</button>
</form>"""
    avatar = (f'<div class="reply-avatar" style="background-image:none;display:flex;align-items:center;'
              f'justify-content:center;font-weight:900;color:#fff;background-color:#0f172a;">'
              f'{_initials(user.get("display_name") or viewer)}</div>' if user else "")
    return f"""<div class="comments-panel" id="comments">
<div class="comments-header"><span>Обсуждение товара</span><span class="topic-flags">{flags}<span class="comments-count" id="comments-count">{len(comments)}</span></span></div>
<div class="comments-list" id="comments-list">{items}</div>
<div class="reply-error" id="reply-error" role="alert"></div>
<div class="reply-box">{avatar}{reply}</div>
</div>"""


def _render(request: Request, product: dict, user: dict | None) -> bytes:
    pid = int(product["id"])
    username = user["username"] if user else None
    is_mod = db.is_moderator(username)
    published = product.get("status") == "published"

    in_cart = db.get_cart_qty(username, pid) if username else 0
    if published:
        cart = templates.render_cart_controls(pid, bool(product.get("in_stock")), in_cart,
                                              int(product.get("limit_qty") or 0))
    else:
        cart = '<div class="cart-slot"><button class="btn-cart" type="button" disabled>Снят с продажи</button></div>'

    price = f'<span>{_money(product["price"])}</span><small>$</small>'
    if product.get("old_price"):
        price += f'<span class="price-old">{_money(product["old_price"])} $</span>'
    badge = (f'<div style="margin-top:8px;"><span class="price-badge">Скидка '
             f'{escape(product["discount"].lstrip("-"))}</span></div>' if product.get("discount") else "")

    left = int(product.get("limit_qty") or 0)
    stock_value = ("Нет в наличии" if not product.get("in_stock") or not published
                   else f"{left} шт." if left else "Без ограничений")
    stock_color = "#10b981" if product.get("in_stock") and published else "#dc2626"
    specs = [
        ("Продавец", "HAWK Corporation" if not product.get("seller") else product["seller"]),
        ("Категория", product.get("category") or "—"),
        ("Рейтинг", f"★ {product.get('rating') or 0} ({product.get('reviews') or 0} отзывов)"),
        ("Опубликован", _date(product.get("created_at")) if product.get("created_at") else "В каталоге HAWK"),
        ("Доставка", f"{db.DELIVERY_DAYS_RANGE[0]}–{db.DELIVERY_DAYS_RANGE[1]} дня после оплаты"),
    ]
    specs_html = "".join(f'<div class="spec-row"><span class="spec-label">{escape(k)}</span>'
                         f'<span class="spec-value">{escape(str(v))}</span></div>' for k, v in specs)
    specs_html += (f'<div class="spec-row"><span class="spec-label">Осталось</span>'
                   f'<span class="spec-value" style="color:{stock_color};">{escape(stock_value)}</span></div>')

    banner = ""
    if not published:
        reason = product.get("removed_reason") or ""
        who = "модератором" if product.get("status") == "removed" else "продавцом"
        banner = (f'<div class="product-banner removed">Товар снят с продажи {who}.'
                  f'{" Причина: " + escape(reason) if reason else ""}</div>')

    likes, liked = db.get_likes(pid, username)
    like_btn = (f'<button type="button" class="like-btn{" active" if liked else ""}" id="like-btn" '
                f'data-id="{pid}" aria-pressed="{"true" if liked else "false"}" title="Нравится">'
                f'<svg viewBox="0 0 24 24"><path d="M1 21h4V9H1v12zm22-11c0-1.1-.9-2-2-2h-6.31l.95-4.57.03-.32c0-.41-.17-.79-.44-1.06L14.17 1 7.59 7.59C7.22 7.95 7 8.45 7 9v10c0 1.1.9 2 2 2h9c.83 0 1.54-.5 1.84-1.22l3.02-7.05c.09-.23.14-.47.14-.73v-2z"/></svg>'
                f'<span>{likes}</span></button>') if user and published else (
                f'<span class="like-btn" title="Лайки"><svg viewBox="0 0 24 24"><path d="M1 21h4V9H1v12zm22-11c0-1.1-.9-2-2-2h-6.31l.95-4.57.03-.32c0-.41-.17-.79-.44-1.06L14.17 1 7.59 7.59C7.22 7.95 7 8.45 7 9v10c0 1.1.9 2 2 2h9c.83 0 1.54-.5 1.84-1.22l3.02-7.05c.09-.23.14-.47.14-.73v-2z"/></svg><span>{likes}</span></span>')

    mod_box = ""
    if is_mod and published:
        pin = ("unpin", "Открепить тему") if product.get("forum_pinned") else ("pin", "Закрепить на форуме")
        close = ("open", "Открыть обсуждение") if product.get("forum_closed") else ("close", "Закрыть обсуждение")
        mod_forms = "".join(
            f'<form method="POST" action="{PATH_FORUM_MODERATE}"><input type="hidden" name="product_id" value="{pid}">'
            f'<button type="submit" class="btn-mod" name="action" value="{a}">{label}</button></form>'
            for a, label in (pin, close))
        mod_box = f"""<div class="mod-box">
<div class="section-title">Модерация</div>
<div class="mod-row">{mod_forms}</div>
<form method="POST" action="{PATH_REMOVE}" id="mod-remove">
<input type="hidden" name="product_id" value="{pid}">
<label for="mod-reason" style="font-size:11px;font-weight:700;color:#7f1d1d;text-transform:uppercase;letter-spacing:.4px;">Причина (увидит продавец)</label>
<textarea id="mod-reason" name="reason" rows="2" maxlength="500" placeholder="Например: запрещённый товар"></textarea>
<button type="submit" class="btn btn-danger">Удалить товар</button>
</form>
</div>"""

    sku = f"HWK-{pid:05d}"
    page = f"""{_STYLE}
<!-- ===== ЛЕВАЯ ПАНЕЛЬ (Товар) ===== -->
<div class="article-panel">
<div class="red-line-decor"></div>
<div class="article-scroll-area">
{banner}
<div class="item-meta-row">
<span class="item-sku">Артикул: {sku}</span>
{_tag(product)}
</div>
{_seller_block(product)}
<h1 class="article-title">{escape(product["name"])}</h1>
{_gallery(product)}
<div class="price-block">
<div>
<div class="price-current">{price}</div>
{badge}
{_stock_line(product)}
</div>
<div class="price-actions">{cart}</div>
</div>
<div class="specs-section">
<div class="section-title">Характеристики</div>
<div class="specs-grid">{specs_html}</div>
</div>
<div class="section-title">Описание</div>
<div class="article-content">
{_tagline(product)}
{_description(product.get("description") or "")}
</div>
{mod_box}
</div><!-- /article-scroll-area -->
<div class="article-footer">
<div class="footer-date">{escape(_date(product.get("created_at")) if product.get("created_at") else "Каталог HAWK")}</div>
<div class="footer-actions">{like_btn}<a class="btn btn-outline" href="/forum" style="padding:8px 14px;">Форум</a><a class="btn btn-outline" href="/marketplace#product-{pid}" style="padding:8px 14px;">← В магазин</a></div>
</div>
</div>

<!-- ===== ПРАВАЯ ПАНЕЛЬ (Обсуждение) ===== -->
{_comments_panel(product, user)}

</div>
{_SCRIPT}"""
    return templates.render("forum_item", detect(request), {
        "TITLE": escape(product["name"]),
        "PRODUCT_PAGE": page,
    })


def handle_product(request: Request) -> Response:
    raw = request.query_get("id") or ""
    product = db.get_product(int(raw)) if raw.isdigit() else None
    user = auth.get_current_user(request)
    if product is None:
        raise errors.HTTPError(404, "Товар не найден")
    if product.get("status") != "published":
        name = user["username"] if user else None
        # Снятый товар видят только его продавец и модераторы.
        if not (name and (name == product.get("seller") or db.is_moderator(name))):
            raise errors.HTTPError(404, "Товар снят с продажи")
    return Response.html(_render(request, product, user))


def handle_remove(request: Request) -> Response:
    user = auth.get_current_user(request)
    if not user:
        return Response.redirect("/login")
    if not db.is_moderator(user["username"]):
        raise errors.HTTPError(403, "Удалять товары могут только модераторы")
    if request.method != "POST":
        return Response.redirect("/marketplace")
    form = {k: (v[0] if v else "") for k, v in
            parse_qs(request.body.decode("utf-8", errors="replace"), keep_blank_values=True).items()}
    raw = form.get("product_id", "")
    if not raw.isdigit():
        raise errors.HTTPError(400, "Не указан товар")
    if not db.remove_product(int(raw), user["username"], form.get("reason", "").strip()):
        raise errors.HTTPError(404, "Товар не найден или уже снят")
    if "application/json" in request.header("accept"):
        return Response(status=200, headers={"Content-Type": "application/json; charset=utf-8"},
                        body=json.dumps({"ok": True}).encode())
    return Response.redirect(f"{PATH}?id={raw}", status=303)


def _form(request: Request) -> dict[str, str]:
    return {k: (v[0] if v else "") for k, v in
            parse_qs(request.body.decode("utf-8", errors="replace"), keep_blank_values=True).items()}


def _json(payload: dict, status: int = 200) -> Response:
    return Response(status=status, headers={"Content-Type": "application/json; charset=utf-8"},
                    body=json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def _wants_json(request: Request) -> bool:
    return "application/json" in request.header("accept")


def _post_user(request: Request) -> tuple[dict | None, Response | None]:
    if request.method != "POST":
        return None, Response.redirect("/forum")
    user = auth.get_current_user(request)
    if user is None:
        if _wants_json(request):
            return None, _json({"ok": False, "error": "Нужно войти в аккаунт"}, 401)
        return None, Response.redirect("/login")
    return user, None


def handle_comment(request: Request) -> Response:
    user, deny = _post_user(request)
    if deny:
        return deny
    form = _form(request)
    raw = form.get("product_id", "")
    if not raw.isdigit():
        raise errors.HTTPError(400, "Не указан товар")
    pid = int(raw)
    comment_id, err = db.add_comment(pid, user["username"], form.get("text", ""))
    if not _wants_json(request):
        return Response.redirect(f"{PATH}?id={pid}#comments", status=303)
    if comment_id is None:
        return _json({"ok": False, "error": err}, 400)
    product = db.get_product(pid)
    comment = next(c for c in db.get_comments(pid) if c["id"] == comment_id)
    html = render_comment(comment, product, user["username"]).replace(
        'class="comment-item"', 'class="comment-item fresh"', 1)
    return _json({"ok": True, "html": html, "count": db.count_comments(pid)})


def handle_comment_delete(request: Request) -> Response:
    user, deny = _post_user(request)
    if deny:
        return deny
    raw = _form(request).get("comment_id", "")
    comment = db.get_comment(int(raw)) if raw.isdigit() else None
    if comment is None or not db.delete_comment(comment["id"], user["username"]):
        if _wants_json(request):
            return _json({"ok": False, "error": "Комментарий не найден или его нельзя удалить"}, 403)
        raise errors.HTTPError(403, "Комментарий нельзя удалить")
    pid = comment["product_id"]
    if not _wants_json(request):
        return Response.redirect(f"{PATH}?id={pid}#comments", status=303)
    return _json({"ok": True, "count": db.count_comments(pid)})


def handle_like(request: Request) -> Response:
    user, deny = _post_user(request)
    if deny:
        return deny
    form = _form(request)
    raw = form.get("product_id", "")
    product = db.get_product(int(raw)) if raw.isdigit() else None
    if product is None or product.get("status") != "published":
        return _json({"ok": False, "error": "Товар не найден"}, 404)
    likes, liked = db.set_like(product["id"], user["username"], form.get("like", "1") != "0")
    if not _wants_json(request):
        return Response.redirect(f"{PATH}?id={product['id']}", status=303)
    return _json({"ok": True, "likes": likes, "liked": liked})


def handle_comment_ban(request: Request) -> Response:
    """Модератор удаляет комментарий и блокирует его автора с указанием причины."""
    user, deny = _post_user(request)
    if deny:
        return deny
    mod = user["username"]
    if not db.is_moderator(mod):
        if _wants_json(request):
            return _json({"ok": False, "error": "Действие доступно только модераторам"}, 403)
        raise errors.HTTPError(403, "Действие доступно только модераторам")
    form = _form(request)
    raw = form.get("comment_id", "")
    comment = db.get_comment(int(raw)) if raw.isdigit() else None
    if comment is None:
        if _wants_json(request):
            return _json({"ok": False, "error": "Комментарий не найден"}, 404)
        raise errors.HTTPError(404, "Комментарий не найден")
    author, pid = comment["username"], comment["product_id"]
    ok, err = db.ban_user(author, mod, form.get("reason", ""))
    if not ok:
        if _wants_json(request):
            return _json({"ok": False, "error": err}, 400)
        raise errors.HTTPError(400, err)
    removed = [comment["id"]] if db.delete_comment(comment["id"], mod) else []
    if form.get("purge") == "1":
        removed += db.hide_user_comments(author, mod)
    log.info("Модератор %s удалил комментарий №%s и заблокировал %s", mod, comment["id"], author)
    if not _wants_json(request):
        return Response.redirect(f"{PATH}?id={pid}#comments", status=303)
    return _json({"ok": True, "username": author, "removed": sorted(set(removed)),
                  "count": db.count_comments(pid),
                  "message": f"Комментарий удалён, пользователь {author} заблокирован"})


_FORUM_ACTIONS = {"pin": {"pinned": True}, "unpin": {"pinned": False},
                  "close": {"closed": True}, "open": {"closed": False}}


def handle_forum_moderate(request: Request) -> Response:
    user, deny = _post_user(request)
    if deny:
        return deny
    if not db.is_moderator(user["username"]):
        raise errors.HTTPError(403, "Действие доступно только модераторам")
    form = _form(request)
    raw, action = form.get("product_id", ""), form.get("action", "")
    if not raw.isdigit() or action not in _FORUM_ACTIONS:
        raise errors.HTTPError(400, "Некорректное действие")
    if not db.set_forum_flags(int(raw), **_FORUM_ACTIONS[action]):
        raise errors.HTTPError(404, "Товар не найден")
    return Response.redirect(f"{PATH}?id={raw}#comments", status=303)


register(PATH, handle_product)
register(PATH_REMOVE, handle_remove)
register(PATH_COMMENT, handle_comment)
register(PATH_COMMENT_DELETE, handle_comment_delete)
register(PATH_LIKE, handle_like)
register(PATH_FORUM_MODERATE, handle_forum_moderate)
register(PATH_COMMENT_BAN, handle_comment_ban)
