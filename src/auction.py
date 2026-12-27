"""Страница «Аукцион» (/auction): лоты, ставки, избранное.

/auction            — страница (лоты из БД, данные в <script id="auction-data">)
/auction/lots       — JSON со свежим состоянием лотов (страница опрашивает его)
/auction/bid        — POST lot_id, amount: ставка; сумма замораживается на балансе
/auction/cancel     — POST lot_id: администрация снимает лот, ставка лидера возвращается
/auction/favorite   — POST lot_id, favorite=1|0
/auction/image?id=N — фото лота
Создание лота — src/create_lot.py (/auction/create).
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, quote

from src import auth, db, templates
from src.balance import format_money
from src.errors import HTTPError
from src.platform import detect
from src.request import Request
from src.response import Response
from src.router import register

log = logging.getLogger("hawk.auction")

PATH = "/auction"
PATH_FAVORITE = "/auction/favorite"
PATH_LOTS = "/auction/lots"
PATH_BID = "/auction/bid"
PATH_CANCEL = "/auction/cancel"
PATH_IMAGE = "/auction/image"


def _ms(iso: str) -> int:
    dt = db.parse_time(iso)
    return int(dt.timestamp() * 1000) if dt else 0


def lot_json(view: dict, username: str | None) -> dict:
    """Лот в том виде, в каком его рисует auction.html."""
    created = db.parse_time(view.get("created_at") or "")
    badges = []
    if view["bids"] >= 5 or view["bidders"] >= 3:
        badges.append("hot")
    if created and datetime.now(timezone.utc) - created < timedelta(hours=48):
        badges.append("new")
    if view["start_price"] >= 20000 or (view.get("buyout_price") or 0) >= 20000:
        badges.append("rare")
    return {
        "id": view["id"],
        "name": view["name"],
        "subtitle": view.get("tagline") or view.get("category") or "",
        "description": view.get("description") or "",
        "image": view.get("image") or "",
        "currentPrice": view["current_price"],
        "minStep": view["bid_step"],
        "minBid": view["min_bid"],
        "buyout": view.get("buyout_price") or 0,
        "bidders": view["bidders"],
        "bids": view["bids"],
        "hasBids": view["has_bids"],
        "leader": view.get("leader_name") or "",
        "isLeader": bool(username) and view["leader"] == username and view["status"] == "active",
        "myBid": view["my_bid"],
        "startsAt": _ms(view["starts_at"]),
        "endsAt": _ms(view["ends_at"]),
        "status": view["status"],
        "winner": view.get("winner_name") or "",
        "isWinner": bool(username) and view.get("winner") == username,
        "userLimit": view.get("user_limit") or 0,
        "badges": badges,
    }


def _state(username: str) -> dict:
    return {
        "balance": db.get_balance(username) or 0,
        "favorites": db.get_auction_favorites(username),
        "lots": [lot_json(v, username) for v in db.list_lots(username)],
        "isAdmin": db.is_admin(username),
        "serverNow": int(datetime.now(timezone.utc).timestamp() * 1000),
    }


def _parse_form(body: bytes) -> dict[str, str]:
    parsed = parse_qs(body.decode("utf-8", errors="replace"), keep_blank_values=True)
    return {k: (v[0] if v else "") for k, v in parsed.items()}


def _json(data: dict, status: int = 200) -> Response:
    return Response(
        status=status,
        headers={"Content-Type": "application/json; charset=utf-8"},
        body=json.dumps(data, ensure_ascii=False).encode("utf-8"),
    )


def _wants_json(request: Request) -> bool:
    return "application/json" in request.header("accept")


def handler(request: Request) -> Response:
    user, redirect = auth.require_user(request)
    if redirect is not None:
        return redirect

    platform = detect(request)
    balance = db.get_balance(user["username"])
    if balance is None:
        return Response.redirect("/login")

    data = _state(user["username"])
    # "</" внутри JSON не даст закрыть <script> раньше времени.
    data_json = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    try:
        body = templates.render(
            "auction",
            platform,
            {"BALANCE": format_money(balance), "AUCTION_DATA": data_json},
        )
    except templates.TemplateNotFound as exc:
        log.error("Не найден шаблон: %s", exc)
        return Response.not_found("auction.html не найден")
    except ValueError as exc:
        log.error("Ошибка рендера auction: %s", exc)
        return Response.server_error(str(exc))
    return Response.html(body)


def handle_favorite(request: Request) -> Response:
    """POST lot_id, favorite=1|0 — добавить лот в избранное или убрать."""
    if request.method != "POST":
        return Response.redirect(PATH)

    user = auth.get_current_user(request)
    if user is None:
        if _wants_json(request):
            return _json({"ok": False, "error": "Нужно войти в аккаунт"}, status=401)
        return Response.redirect("/login")

    form = _parse_form(request.body)
    try:
        lot_id = int(form.get("lot_id", "").strip())
    except ValueError:
        raise HTTPError(400, "Некорректный lot_id")
    if lot_id <= 0:
        raise HTTPError(400, "Некорректный lot_id")

    favorite = form.get("favorite", "1") != "0"
    db.set_auction_favorite(user["username"], lot_id, favorite)
    favorites = db.get_auction_favorites(user["username"])

    if _wants_json(request):
        return _json({"ok": True, "lot_id": lot_id, "favorite": favorite, "favorites": favorites})
    return Response.redirect(PATH)


def _api_user(request: Request) -> tuple[dict | None, Response | None]:
    user = auth.get_current_user(request)
    if user is None:
        return None, _json({"ok": False, "error": "Нужно войти в аккаунт"}, status=401)
    return user, None


def handle_lots(request: Request) -> Response:
    user, deny = _api_user(request)
    if deny:
        return deny
    return _json({"ok": True, **_state(user["username"])})


def handle_bid(request: Request) -> Response:
    if request.method != "POST":
        return Response.redirect(PATH)
    user, deny = _api_user(request)
    if deny:
        return deny
    form = _parse_form(request.body)
    lot_raw, amount_raw = form.get("lot_id", "").strip(), form.get("amount", "").strip()
    if not lot_raw.isdigit() or not amount_raw.isdigit():
        return _json({"ok": False, "error": "Укажите лот и сумму ставки целым числом"}, status=400)
    ok, message = db.place_bid(int(lot_raw), user["username"], int(amount_raw))
    payload = {"ok": ok, ("message" if ok else "error"): message, **_state(user["username"])}
    return _json(payload, status=200 if ok else 409)


def handle_cancel(request: Request) -> Response:
    if request.method != "POST":
        return Response.redirect(PATH)
    user, deny = _api_user(request)
    if deny:
        return deny
    if not db.is_admin(user["username"]):
        return _json({"ok": False, "error": "Снимать лоты может только администрация"}, status=403)
    form = _parse_form(request.body)
    raw = form.get("lot_id", "").strip()
    if not raw.isdigit() or not db.cancel_lot(int(raw), user["username"], form.get("reason", "").strip()):
        return _json({"ok": False, "error": "Лот не найден или торги уже завершены"}, status=404)
    return _json({"ok": True, "message": "Лот снят с торгов, ставка лидера возвращена",
                  **_state(user["username"])})


def handle_image(request: Request) -> Response:
    raw = request.query_get("id") or ""
    item = db.get_lot_file(int(raw)) if raw.isdigit() else None
    if item is None:
        raise HTTPError(404, "Фото не найдено")
    try:
        data = item["path"].read_bytes()
    except FileNotFoundError:
        log.error("Фото лота пропало с диска: %s", item["path"])
        raise HTTPError(404, "Фото не найдено")
    return Response(status=200, body=data, headers={
        "Content-Type": item["content_type"],
        "Content-Disposition": f"inline; filename*=UTF-8''{quote(item['original_name'])}",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "public, max-age=86400",
    })


register(PATH, handler)
register(PATH_FAVORITE, handle_favorite)
register(PATH_LOTS, handle_lots)
register(PATH_BID, handle_bid)
register(PATH_CANCEL, handle_cancel)
register(PATH_IMAGE, handle_image)
