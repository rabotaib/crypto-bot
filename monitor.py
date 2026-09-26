#!/usr/bin/env python3
"""CRYPTO MONITOR v7.4: каналы + лестницы + фазы/ATR + фандинг/L-S + TOTAL3 + свинг (тест).
Старое: зрение + Sonnet + алерты + команды + трейлинг + журнал + статистика + пульс."""
import json, time, urllib.request, urllib.parse
from datetime import datetime, timezone, timedelta
from pathlib import Path

BASE = Path(__file__).parent
CONFIG_FILE = BASE / "config.json"
STATE_FILE = BASE / "state.json"
VERSION = "7.9"
CG_URL = "https://api.coingecko.com/api/v3/simple/price"


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=1),
                          encoding="utf-8")


def fetch_prices(ids):
    global _last_prices
    q = urllib.parse.urlencode({"ids": ",".join(ids), "vs_currencies": "usd"})
    req = urllib.request.Request(CG_URL + "?" + q,
                                 headers={"User-Agent": "cm/2.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        out = {k: v.get("usd") for k, v in json.loads(r.read().decode()).items()}
    if len(out) > 3:
        _last_prices = dict(_last_prices, **out)
    return out


def tg(token, method, **params):
    url = "https://api.telegram.org/bot" + token + "/" + method
    data = urllib.parse.urlencode(params).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data),
                                    timeout=25) as r:
            return json.loads(r.read().decode())
    except Exception as e:
        body = ""
        try:
            body = e.read().decode()[:200]
        except Exception:
            pass
        print("[!] tg", method, e, body, flush=True)
        return None



KEYBOARD = json.dumps({
    "keyboard": [["\U0001F4CB План", "\U0001F5DE\uFE0F Сводка"],
                 ["\U0001FA99 Монеты", "\U0001F4BC Портфель"],
                 ["\U0001F30D Рынок", "\U0001F504 Свинг"],
                 ["\U0001F4C8 Уровни", "\u2699\uFE0F Ещё"]],
    "resize_keyboard": True, "is_persistent": True}, ensure_ascii=False)

BTN = {"План": "/plan", "Сводка": "/feedlast", "Монеты": "/coins",
       "Портфель": "/portfolio", "Уровни": "/levels", "Ещё": "/more",
       "Рынок": "/market", "Свинг": "/swing"}


def send(cfg, text, keyboard=False):
    tok = cfg["telegram"]["bot_token"]
    cid = cfg["telegram"]["chat_id"]
    chunks = [text[i:i + 3800] for i in range(0, len(text), 3800)] or [""]
    for n, chunk in enumerate(chunks):
        kw = {"chat_id": cid, "text": chunk, "parse_mode": "HTML"}
        if keyboard and n == len(chunks) - 1:
            kw["reply_markup"] = KEYBOARD
        r = tg(tok, "sendMessage", **kw)
        if not r or not r.get("ok"):
            plain = chunk.replace("<b>", "").replace("</b>", "")
            plain = plain.replace("<", "(").replace(">", ")")
            kw2 = {"chat_id": cid, "text": plain}
            if keyboard and n == len(chunks) - 1:
                kw2["reply_markup"] = KEYBOARD
            r2 = tg(tok, "sendMessage", **kw2)
            print("[send] HTML отклонён, отправлено простым текстом:",
                  bool(r2 and r2.get("ok")), flush=True)


def find_coin(cfg, sym):
    for c in cfg["coins"]:
        if c["symbol"].upper() == sym.upper():
            return c
    return None


def fmt(x):
    return format(float(x), ".10g")


# ---------- команды ----------

def cmd_status(cfg, state, prices):
    out = ["<b>Статус</b>"]
    for c in cfg["coins"]:
        p = prices.get(c["coingecko_id"])
        line = c["symbol"] + ": $" + (fmt(p) if p else "?")
        if c.get("paused"):
            line += " ⏸"
        for l in c.get("levels", []):
            arrow = "↑" if l["direction"] == "above" else "↓"
            line += " | " + l["type"] + arrow + fmt(l["price"])
        tr = state.get("trail", {}).get(c["symbol"])
        if tr:
            line += " | trail -" + str(tr["pct"]) + "% max$" + fmt(tr["max"])
        out.append(line)
    return "\n".join(out)


def cmd_set(cfg, sym, kind, price):
    c = find_coin(cfg, sym)
    if not c:
        return "Не знаю " + sym
    t = "emergency" if kind in ("stop", "emergency") else "sell"
    d = "below" if t == "emergency" else "above"
    c["levels"] = [l for l in c.get("levels", []) if l["type"] != t]
    c["levels"].append({"type": t, "direction": d, "price": float(price),
                        "action": ("АВАРИЙНЫЙ: весь " if t == "emergency"
                                   else "Продать по плану ") + c["symbol"]})
    save_json(CONFIG_FILE, cfg)
    return c["symbol"] + ": " + t + " → $" + fmt(price)


def cmd_add(cfg, sym, cg_id):
    if find_coin(cfg, sym):
        return sym + " уже есть"
    cfg["coins"].append({"symbol": sym.upper(), "coingecko_id": cg_id,
                         "levels": []})
    save_json(CONFIG_FILE, cfg)
    return "Добавил " + sym.upper() + " (" + cg_id + "). Задай уровни: /set"


def cmd_del(cfg, sym):
    c = find_coin(cfg, sym)
    if not c:
        return "Не знаю " + sym
    cfg["coins"].remove(c)
    save_json(CONFIG_FILE, cfg)
    return "Удалил " + c["symbol"]


def cmd_pause(cfg, sym, on):
    c = find_coin(cfg, sym)
    if not c:
        return "Не знаю " + sym
    c["paused"] = on
    save_json(CONFIG_FILE, cfg)
    return c["symbol"] + (": пауза" if on else ": снова слежу")


def cmd_trail(state, cfg, sym, pct, price):
    c = find_coin(cfg, sym)
    if not c:
        return "Не знаю " + sym
    if price is None:
        return "Нет цены для " + sym + ", попробуй через минуту"
    auto = pct is None
    if auto:
        reg = state.get("market", {}).get("regimes", {}).get(c["symbol"])
        atr = (reg or {}).get("det", {}).get("atr")
        if not atr:
            cs = fetch_daily(c["symbol"])
            atr = calc_atr(cs) if cs else None
        if not atr:
            return "Не смог посчитать ATR для " + sym + " — укажи процент: /trail " + sym + " 15"
        pct = round(max(trail_floor(c["symbol"]), min(2.5 * atr / price * 100, 35.0)), 1)
    state.setdefault("trail", {})[c["symbol"]] = {"pct": float(pct), "max": price,
                                                  "auto": auto}
    save_json(STATE_FILE, state)
    return ("Трейлинг " + c["symbol"] + ": -" + str(pct) + "% от максимума" +
            (" (2.5×ATR, пересчёт ежедневно)" if auto else " (вручную)") +
            ", старт $" + fmt(price))


def cmd_sold(state, sym, pct, price):
    state.setdefault("journal", []).append({
        "t": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sym": sym.upper(), "pct": float(pct), "price": float(price)})
    save_json(STATE_FILE, state)
    return ("Записал: " + sym.upper() + " -" + str(pct) + "% @ $" +
            fmt(price))


def apply_portfolio_snapshot(cfg, assets):
    """Скрин портфеля = источник истины. Обновляем остатки, показываем разницу."""
    if not assets:
        return "Вижу портфель, но не смог прочитать позиции. Пришли скрин крупнее"
    h = cfg.setdefault("holdings", {})
    seen, changed, added = set(), [], []
    for a in assets:
        sym = str(a.get("symbol", "")).upper().strip()
        q = a.get("qty")
        if not sym or q is None:
            continue
        try:
            q = float(q)
        except (TypeError, ValueError):
            continue
        seen.add(sym)
        old = h.get(sym)
        if old is None:
            added.append(sym + ": " + fmt(q))
        elif abs(float(old) - q) > max(abs(float(old)) * 0.001, 1e-9):
            changed.append(sym + ": " + fmt(float(old)) + " \u2192 " + fmt(q))
        h[sym] = q
    missing = [s for s in h if s not in seen]
    save_json(CONFIG_FILE, cfg)
    out = ["\U0001F4CB Портфель принят как факт. Позиций на скрине: " +
           str(len(seen))]
    if changed:
        out.append("")
        out.append("<b>Изменения:</b>")
        out += changed
    if added:
        out.append("")
        out.append("<b>Новые:</b>")
        out += added
    if not changed and not added:
        out.append("Расхождений с моими данными нет")
    if missing:
        out.append("")
        out.append("Не было на скрине (оставил как есть): " +
                   ", ".join(missing))
        out.append("Если позиция закрыта: /qty SYM 0")
    out.append("")
    out.append("Смотри /portfolio")
    return "\n".join(out)


def cmd_export(cfg, state):
    """Слепок данных для восстановления после переустановки."""
    dump = {"holdings": cfg.get("holdings", {}),
            "journal": state.get("journal", [])[-60:],
            "trail": state.get("trail", {}),
            "groups": cfg.get("groups", {})}
    return "BACKUP " + json.dumps(dump, ensure_ascii=False, separators=(",", ":"))


def cmd_import(cfg, state, payload):
    try:
        d = json.loads(payload)
    except Exception as e:
        return "Не смог разобрать бэкап: " + str(e)
    n = 0
    if isinstance(d.get("holdings"), dict) and d["holdings"]:
        cfg["holdings"] = {k.upper(): float(v) for k, v in d["holdings"].items()}
        n += len(cfg["holdings"])
    if isinstance(d.get("groups"), dict) and d["groups"]:
        cfg["groups"] = d["groups"]
    if isinstance(d.get("journal"), list):
        state["journal"] = d["journal"]
    if isinstance(d.get("trail"), dict):
        state["trail"] = d["trail"]
    save_json(CONFIG_FILE, cfg)
    save_json(STATE_FILE, state)
    return ("\u2705 Восстановлено: " + str(n) + " позиций, " +
            str(len(state.get("journal", []))) + " сделок в журнале. /portfolio")


def maybe_backup(cfg, state):
    """Раз в сутки шлём слепок в чат — чтобы был под рукой перед обновлением."""
    if time.time() - state.get("last_backup", 0) < 86400:
        return None
    state["last_backup"] = time.time()
    save_json(STATE_FILE, state)
    return ("\U0001F4BE Бэкап данных (сохрани перед обновлением, "
            "восстановление: /import ...)\n\n" + cmd_export(cfg, state))


def extract_trade(cfg, state, answer, prices):
    """Ищем строку TRADE:{...} в ответе ИИ, пишем сделку, чистим ответ."""
    if "TRADE:" not in answer:
        return answer, None
    i = answer.index("TRADE:")
    tail = answer[i + 6:]
    depth, end = 0, None
    for n, ch in enumerate(tail):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = n + 1
                break
    if end is None:
        return answer, None
    raw, rest = tail[:end], (answer[:i] + tail[end:]).strip()
    try:
        d = json.loads(raw)
        sym = str(d["symbol"]).upper()
        qty = float(d["qty"])
        price = float(d.get("price") or 0)
        got_sym = str(d.get("got_symbol") or "USDT").upper()
    except Exception as e:
        print("[trade]", e, raw, flush=True)
        return rest or answer, None
    if not price:
        cid = {c["symbol"]: c["coingecko_id"] for c in cfg["coins"]}.get(sym)
        price = prices.get(cid) or 0
    usd = round(qty * price, 2) if price else None
    got_qty = usd if got_sym in ("USDT", "USDC") else None
    if got_qty is None and usd and d.get("got_qty"):
        got_qty = float(d["got_qty"])
    elif got_qty is None and usd:
        gc = {c["symbol"]: c["coingecko_id"] for c in cfg["coins"]}.get(got_sym)
        gp = prices.get(gc) if gc else None
        if gp:
            got_qty = round(usd / gp, 8)
    conf = record_trade(cfg, state, sym, qty, got_sym, got_qty, usd,
                        price, src="тексту")
    return (conf + ("\n\n" + rest if rest else "")), sym


# ---------- v7.6: боковик после 3-го касания (информационно; бэктест 22.09) ----------

def _atr_series(cs, n=14):
    out, a = [], None
    for i, x in enumerate(cs):
        if i == 0:
            tr = x["h"] - x["l"]
        else:
            pc = cs[i - 1]["c"]
            tr = max(x["h"] - x["l"], abs(x["h"] - pc), abs(x["l"] - pc))
        a = tr if a is None else a + (tr - a) / n
        out.append(a)
    return out


def _median(v):
    v = sorted(v)
    m = len(v) // 2
    return v[m] if len(v) % 2 else (v[m - 1] + v[m]) / 2


def detect_corridor(cs, W=30, k=0.5):
    """Прогон по закрытым свечам. Возвращает dict: active (top,bot,since,touches)
    или last_break (dir, day index), плюс флаг, что пробой был на последней свече."""
    n = len(cs)
    if n < 14 + W + 3:
        return None
    H = [x["h"] for x in cs]; L = [x["l"] for x in cs]; C = [x["c"] for x in cs]
    A = _atr_series(cs)
    sh = [False] * n; sl = [False] * n
    for i in range(2, n - 2):
        if H[i] == max(H[i - 2:i + 3]):
            sh[i] = True
        if L[i] == min(L[i - 2:i + 3]):
            sl[i] = True
    cur, last_brk, min_start = None, None, 0
    for t in range(n):
        if cur is not None:
            up = C[t] > cur["top"] + k * A[t]
            dn = C[t] < cur["bot"] - k * A[t]
            if up or dn:
                last_brk = dict(cur, brk=t, dir="up" if up else "down")
                cur = None
                min_start = t + 1
            continue
        if t < 14 + W:
            continue
        s0, s1 = max(t - W + 1, min_start, 2), t - 2
        if s1 <= s0:
            continue
        ih = [i for i in range(s0, s1 + 1) if sh[i]]
        il = [i for i in range(s0, s1 + 1) if sl[i]]
        if not ih or not il:
            continue
        a = A[t]
        top, bot = _median([H[i] for i in ih]), _median([L[i] for i in il])
        w = top - bot
        if w < 2 * a or w > 6 * a:
            continue
        th = [i for i in ih if abs(H[i] - top) <= 0.5 * a]
        tl = [i for i in il if abs(L[i] - bot) <= 0.5 * a]
        if not (th and tl and len(th) + len(tl) >= 3):
            continue
        f = min(th + tl)
        if any(c < bot - 0.5 * a or c > top + 0.5 * a for c in C[f:t + 1]):
            continue
        cur = {"top": top, "bot": bot, "conf": t, "first": f, "touch": len(th) + len(tl)}
    res = {"n": n}
    if cur:
        res["active"] = {"top": _sig(cur["top"]), "bot": _sig(cur["bot"]),
                         "days": n - 1 - cur["first"], "touch": cur["touch"]}
    if last_brk:
        res["last_break"] = {"dir": last_brk["dir"], "ago": n - 1 - last_brk["brk"],
                             "top": _sig(last_brk["top"]), "bot": _sig(last_brk["bot"])}
    return res


def corridor_line(sym, reg):
    c = (reg or {}).get("corr")
    if not c:
        return ""
    if c.get("active"):
        a = c["active"]
        return ("\u2B0C Боковик $" + fmt(a["bot"]) + "–" + fmt(a["top"]) + ", " +
                str(a["days"]) + " дн., касаний " + str(a["touch"]))
    b = c.get("last_break")
    if b and b["ago"] <= 10:
        return ("\u2B0C Вышел из боковика $" + fmt(b["bot"]) + "–" + fmt(b["top"]) +
                (" вверх" if b["dir"] == "up" else " вниз") + " " +
                ("сегодня" if b["ago"] == 0 else str(b["ago"]) + " дн. назад"))
    return ""


def corridor_alert(sym, c, held):
    """Алерт только в день пробоя и только по монетам в портфеле."""
    b = (c or {}).get("last_break")
    if not held or not b or b["ago"] != 0:
        return None
    if b["dir"] == "down":
        return ("\U0001F534 <b>" + sym + "</b>: пробой боковика $" + fmt(b["bot"]) + "–" +
                fmt(b["top"]) + " ВНИЗ по закрытию дня\n"
                "Бэктест: продолжение вниз в 54–57% случаев, ложных 34%. "
                "Не повод продавать всё, но проверь трейлинг и уровень слома (/card " + sym + ")")
    return ("\U0001F7E2 <b>" + sym + "</b>: пробой боковика $" + fmt(b["bot"]) + "–" +
            fmt(b["top"]) + " вверх по закрытию дня\n"
            "Бэктест: 40% ложных, через 10 дней цена в среднем ниже точки пробоя. "
            "НЕ повод докупать — держим трейлинг")


# ---------- v7.5: сделка со скрина/текста сама закрывает транш и ставит трейлинг ----------

STABLES = ("USDT", "USDC", "DAI", "USDE")


def trail_floor(sym):
    """Минимальный зазор трейлинга: у MNT/TWT свечи псевдо, ATR занижен."""
    return 12.0 if sym in NO_CDC else 5.0


def after_trade(cfg, state, sold_sym, sold_qty, got_sym, got_qty, usd):
    """Вызывается после записи сделки. Возвращает строку-пояснение."""
    notes = []
    try:
        sold_sym = (sold_sym or "").upper()
        got_sym = (got_sym or "").upper()
        lad_all = cfg.get("ladders", {})
        # ПОКУПКА монеты из плана
        if got_sym in lad_all and got_qty:
            spent = None
            if sold_sym in STABLES and sold_qty:
                spent = float(sold_qty)
            elif usd:
                spent = float(usd)
            price = (spent / float(got_qty)) if spent and got_qty else None
            if spent:
                lad = lad_all[got_sym]
                left = spent
                closed, cut = [], None
                for i, s in enumerate(lad["steps"]):
                    if s.get("done") or left <= 0:
                        continue
                    need = float(s.get("usd", 0) or 0)
                    if need <= 0:
                        continue
                    if left >= need * 0.7:
                        s["done"] = True
                        closed.append(i)
                        left -= need
                    else:
                        s["usd"] = round(need - left)
                        cut = (i, s["usd"])
                        left = 0
                        break
                save_json(CONFIG_FILE, cfg)
                if closed:
                    notes.append("Лестница " + got_sym + ": закрыт транш " +
                                 ", ".join("Т" + str(i) if i else "по рынку" for i in closed))
                if cut:
                    notes.append("Лестница " + got_sym + ": в транше " +
                                 ("Т" + str(cut[0]) if cut[0] else "по рынку") +
                                 " осталось докупить $" + str(cut[1]))
            tr = state.setdefault("trail", {})
            if got_sym not in tr:
                c = find_coin(cfg, got_sym)
                p = price
                if not p and c:
                    try:
                        p = fetch_prices([c["coingecko_id"]]).get(c["coingecko_id"])
                    except Exception:
                        p = None
                if p:
                    notes.append(cmd_trail(state, cfg, got_sym, None, p))
        # ПРОДАЖА: позиция закрыта целиком → снять трейлинг
        if sold_sym and sold_sym not in STABLES:
            h = cfg.get("holdings", {})
            if float(h.get(sold_sym, 0) or 0) <= 0 and sold_sym in state.get("trail", {}):
                state["trail"].pop(sold_sym, None)
                notes.append("Позиция " + sold_sym + " закрыта, трейлинг снят")
            elif sold_sym in state.get("trail", {}):
                notes.append("Трейлинг " + sold_sym + " остаётся на остаток")
        save_json(STATE_FILE, state)
    except Exception as e:
        print("[after_trade]", e, flush=True)
    return ("\n" + "\n".join(notes)) if notes else ""


# ---------- v7.8: единая запись сделки (скрин / текст / команда) ----------

LEG_TTL = 900          # 15 минут на вторую половину обмена


def _up(x):
    return str(x).upper() if x else None


def _usd_of(cfg, sym, qty):
    """Оценка половины сделки в долларах."""
    if not sym or not qty:
        return None
    try:
        if sym in STABLES:
            return round(float(qty), 2)
        c = find_coin(cfg, sym)
        if not c:
            return None
        p = (_last_prices or {}).get(c["coingecko_id"])
        if not p:
            p = fetch_prices([c["coingecko_id"]]).get(c["coingecko_id"])
        return round(float(qty) * float(p), 2) if p else None
    except Exception:
        return None


def _leg_txt(sent_sym, sent_qty, got_sym, got_qty):
    a = (fmt(sent_qty) + " " + sent_sym) if sent_sym and sent_qty else "?"
    b = (fmt(got_qty) + " " + got_sym) if got_sym and got_qty else "?"
    return a + " \u2192 " + b


def commit_trade(cfg, state, sent_sym, sent_qty, got_sym, got_qty, usd, rate):
    """Пишет в журнал, двигает остатки, дёргает лестницу и трейлинг."""
    e = {"t": datetime.now(timezone.utc).isoformat(timespec="seconds"),
         "sym": sent_sym, "qty": sent_qty,
         "got_sym": got_sym, "got_qty": got_qty,
         "price": rate, "usd": usd}
    state.setdefault("journal", []).append(e)
    state.pop("leg", None)
    state.pop("pending_trade", None)
    save_json(STATE_FILE, state)
    upd = apply_trade_to_holdings(cfg, sent_sym, sent_qty, got_sym, got_qty)
    extra = after_trade(cfg, state, sent_sym, sent_qty, got_sym, got_qty, usd)
    kind = "Покупка" if (got_sym and got_sym not in STABLES) else "Продажа"
    return ("\U0001F4F8 " + kind + ": " + _leg_txt(sent_sym, sent_qty, got_sym, got_qty) +
            (" (~$" + str(usd) + ")" if usd else "") +
            ("\nПортфель обновлён (/portfolio)" if upd else "") + extra +
            "\n\u26A0\uFE0F Сверь цифры. Ошибся — /undo")


def record_trade(cfg, state, sent_sym, sent_qty, got_sym, got_qty,
                 usd=None, rate=None, src="скрин"):
    # --- склейка с ранее присланной половиной ---
    leg = state.get("leg") or {}
    merged = False
    if leg and (time.time() - float(leg.get("t", 0))) < LEG_TTL:
        if not sent_sym and leg.get("sent_sym") and not leg.get("got_sym"):
            sent_sym, sent_qty = leg["sent_sym"], leg["sent_qty"]
            merged = True
        elif not got_sym and leg.get("got_sym") and not leg.get("sent_sym"):
            got_sym, got_qty = leg["got_sym"], leg["got_qty"]
            merged = True
    # --- половина обмена: ждём вторую, ничего не пишем ---
    if not (sent_sym and sent_qty) or not (got_sym and got_qty):
        state["leg"] = {"t": time.time(), "sent_sym": sent_sym,
                        "sent_qty": sent_qty, "got_sym": got_sym,
                        "got_qty": got_qty}
        save_json(STATE_FILE, state)
        half = ("отдал " + fmt(sent_qty) + " " + sent_sym) if sent_sym and sent_qty \
            else ("получил " + fmt(got_qty) + " " + got_sym)
        return ("\u23F3 Вижу только половину обмена: " + half + ".\n"
                "Ничего не записал — жду вторую половину.\n"
                "Пришли вторым скрином блок «" +
                ("Получить" if sent_sym else "Отправить") + "» (15 минут) "
                "или впиши одной строкой:\n"
                "/trade ОТДАЛ КОЛ-ВО ПОЛУЧИЛ КОЛ-ВО\n"
                "например: /trade USDT 1000 ETH 0.3686438")
    sent_qty = float(sent_qty)
    got_qty = float(got_qty)
    if usd is None:
        usd = _usd_of(cfg, sent_sym, sent_qty) or _usd_of(cfg, got_sym, got_qty)
    if not rate and got_qty:
        rate = round(sent_qty / got_qty, 10) if sent_sym in STABLES else \
            (round(got_qty / sent_qty, 10) if got_sym in STABLES else None)
    # --- защита: нельзя отдать больше, чем числится в портфеле ---
    have = float((cfg.get("holdings") or {}).get(sent_sym, 0) or 0)
    if sent_sym not in STABLES and sent_qty > have * 1.02:
        state["pending_trade"] = {"sent_sym": sent_sym, "sent_qty": sent_qty,
                                  "got_sym": got_sym, "got_qty": got_qty,
                                  "usd": usd, "rate": rate}
        state.pop("leg", None)
        save_json(STATE_FILE, state)
        return ("\u26A0\uFE0F <b>Стоп, не записал.</b> По " + src + " ты отдал " +
                fmt(sent_qty) + " " + sent_sym + ", а в портфеле числится " +
                fmt(have) + ".\n"
                "Отдать больше, чем есть, нельзя — скорее всего половины "
                "обмена перепутаны местами или остаток устарел.\n\n"
                "Сделка как я её понял: " +
                _leg_txt(sent_sym, sent_qty, got_sym, got_qty) + "\n"
                "Всё верно \u2192 /confirm   |   неверно \u2192 /cancel\n"
                "Если просто устарел остаток: /qty " + sent_sym + " ФАКТ, потом /confirm")
    out = commit_trade(cfg, state, sent_sym, sent_qty, got_sym, got_qty, usd, rate)
    if merged:
        out = "\U0001F517 Склеил две половины обмена.\n" + out
    return out


def cmd_confirm(cfg, state):
    p = state.get("pending_trade")
    if not p:
        return "Нечего подтверждать"
    return commit_trade(cfg, state, p["sent_sym"], p["sent_qty"],
                        p["got_sym"], p["got_qty"], p.get("usd"), p.get("rate"))


def cmd_cancel(state):
    had = bool(state.pop("pending_trade", None)) | bool(state.pop("leg", None))
    save_json(STATE_FILE, state)
    return "Отменил, ничего не записано" if had else "Нечего отменять"


def cmd_trade(cfg, state, a):
    """/trade ОТДАЛ КОЛ-ВО ПОЛУЧИЛ КОЛ-ВО"""
    if len(a) != 4:
        return ("Формат: /trade ОТДАЛ КОЛ-ВО ПОЛУЧИЛ КОЛ-ВО\n"
                "покупка: /trade USDT 1000 ETH 0.3686438\n"
                "продажа: /trade ARB 3766.5 USDT 794.93")
    try:
        return record_trade(cfg, state, _up(a[0]), float(a[1]),
                            _up(a[2]), float(a[3]), src="команде")
    except ValueError:
        return "Количество должно быть числом: /trade USDT 1000 ETH 0.3686438"


def cmd_undo(cfg, state):
    j = state.get("journal", [])
    if not j:
        return "Журнал пуст, откатывать нечего"
    e = j[-1]
    if not (e.get("qty") and e.get("got_qty")):
        j.pop()
        save_json(STATE_FILE, state)
        return "Убрал неполную запись из журнала"
    # обратная операция: вернуть отданное, списать полученное
    apply_trade_to_holdings(cfg, e.get("got_sym"), e.get("got_qty"),
                            e.get("sym"), e.get("qty"))
    j.pop()
    save_json(STATE_FILE, state)
    return ("\u21A9\uFE0F Откатил: " +
            _leg_txt(e.get("sym"), e.get("qty"), e.get("got_sym"), e.get("got_qty")) +
            "\nПроверь /portfolio — округления при обнулении пыли не "
            "восстанавливаются, поправь через /qty при расхождении")


def cmd_journal(state):
    j = state.get("journal", [])
    if not j:
        return "Журнал пуст"
    out = ["<b>Журнал сделок</b>"]
    for e in j[-20:]:
        what = ("-" + str(e["pct"]) + "%") if e.get("pct") else \
               (str(e.get("qty", "?")) + " шт")
        got = ""
        if e.get("got_qty"):
            got = " → " + str(e["got_qty"]) + " " + e.get("got_sym", "")
        out.append(e["t"][5:16] + " " + e["sym"] + " " + what + got)
    return "\n".join(out)


GROUPS = {"core": "ЯДРО", "sell": "НА ПРОДАЖУ", "cash": "КЭШ"}


def cmd_portfolio(cfg, state, prices):
    """Оценка портфеля: количество, курс, сумма в USDT, итог."""
    h = cfg.get("holdings", {})
    if not h:
        return "Холдинги не заданы. Задай: /qty SYM КОЛИЧЕСТВО"
    ids = {c["symbol"]: c["coingecko_id"] for c in cfg["coins"]}
    ids.setdefault("USDT", "tether")
    extra = cfg.get("extra_ids", {})
    ids.update(extra)
    need = [ids[s] for s in h if s in ids]
    live = {}
    try:
        live = fetch_prices(sorted(set(need)))
    except Exception as e:
        print("[pf] prices:", e, flush=True)
    live.update({ids[s]: prices[ids[s]] for s in h
                 if s in ids and ids[s] in prices})
    groups = cfg.get("groups", {})
    rows, totals = {"core": [], "sell": [], "cash": []}, {"core": 0.0,
                                                         "sell": 0.0,
                                                         "cash": 0.0}
    unknown = []
    for sym, qty in h.items():
        cid = ids.get(sym)
        p = live.get(cid) if cid else None
        if p is None or (sym in ("GRAM",) and float(p) < 0.01):
            unknown.append(sym)
            continue
        usd = float(qty) * float(p)
        g = groups.get(sym, "sell" if sym not in ("USDT",) else "cash")
        rows[g].append((usd, sym, qty, p))
        totals[g] += usd
    total = sum(totals.values())
    out = ["<b>ПОРТФЕЛЬ</b>"]
    for g in ("core", "sell", "cash"):
        if not rows[g]:
            continue
        share = totals[g] / total * 100 if total else 0
        out.append("")
        out.append("<b>" + GROUPS[g] + "</b> $" + str(round(totals[g])) +
                   " (" + str(round(share)) + "%)")
        for usd, sym, qty, p in sorted(rows[g], reverse=True):
            out.append(sym + ": " + fmt(qty) + " × $" + fmt(p) +
                       " = $" + str(round(usd, 2)))
    out.append("")
    out.append("<b>ИТОГО: $" + str(round(total, 2)) + "</b>")
    if unknown:
        out.append("Без цены: " + ", ".join(unknown))
    return "\n".join(out)


def cmd_qty(cfg, sym, qty):
    sym = sym.upper()
    h = cfg.setdefault("holdings", {})
    if float(qty) == 0:
        h.pop(sym, None)
        save_json(CONFIG_FILE, cfg)
        return "Убрал " + sym + " из портфеля"
    h[sym] = float(qty)
    save_json(CONFIG_FILE, cfg)
    return sym + ": " + fmt(float(qty)) + " шт записано"


def apply_trade_to_holdings(cfg, sym, qty, got_sym, got_qty):
    """После сделки: вычесть проданное, прибавить полученное."""
    h = cfg.setdefault("holdings", {})
    try:
        if sym and qty:
            before = float(h.get(sym, 0))
            h[sym] = max(0.0, before - float(qty))
            # пыль после продажи "почти всего" — обнуляем
            if h[sym] < max(before * 0.01, 1e-9):
                h.pop(sym, None)
        if got_sym and got_qty:
            h[got_sym] = float(h.get(got_sym, 0)) + float(got_qty)
        save_json(CONFIG_FILE, cfg)
        return True
    except Exception as e:
        print("[holdings]", e, flush=True)
        return False


HELP = ("СДЕЛКИ: присылай скрин из SafePal — бот запишет, закроет транш лестницы и поставит трейлинг. "
        "Видна только одна половина обмена — пришли вторым скрином вторую, бот склеит.\n"
        "Вручную: /trade ОТДАЛ КОЛ-ВО ПОЛУЧИЛ КОЛ-ВО (/trade USDT 1000 ETH 0.3686438)\n"
        "/undo — откатить последнюю сделку, /confirm и /cancel — на спорную\n\n"
        "/plan — план входа по 14 монетам\n"
        "/market — слой 0: фаза BTC, ширина, TOTAL3, события\n"
        "/regime [now] — фазы по монетам, /score — счёт фаз\n"
        "/pos [now] — фандинг, OI, доля лонгов\n"
        "/swing [SYM|now|paper|live|off|conf N] — свинг-модуль, /sscore — счёт\n"
        "/event add SYM ГГГГ-ММ-ДД текст — календарь разлоков, /events\n"
        "/drift N — порог авто-пересчёта уровней по монете (по умолчанию 20%)\n"
        "/trail SYM — трейлинг по ATR (2.5×), /trail SYM 15 — вручную, /untrail SYM\n"
        "/card SYM — карточка монеты\n"
        "/levels [apply|drop|now] — уровни лестниц\n"
        "/bought SYM N — отметить транш исполненным\n"
        "/status — уровни и цены\n"
        "/set SYM sell|stop ЦЕНА — задать уровень\n"
        "/add SYM coingecko_id — добавить монету\n"
        "/del SYM — убрать монету\n"
        "/pause SYM, /resume SYM\n"

        "/sold SYM ПРОЦЕНТ ЦЕНА — записать продажу\n"
        "/portfolio — баланс с оценкой в USDT\n"
        "/journal — история сделок\n"
        "/qty SYM КОЛИЧЕСТВО — поправить остаток\n"
        "Скрин сделки → запись в журнал. Скрин портфеля → пересинхрон остатков\n"
        "/ask ВОПРОС — спросить ИИ (или просто текст/скрин сделки)\n"
        "/stats — статистика продаж\n"
        "/ping — проверка что жив\n"
        "/menu — показать кнопки\n"
        "/version — версия, /rollback — откат, /restart\n"
        "ОБНОВЛЕНИЕ: /update — скачать свежую версию с GitHub и поставить\n"
        "/autoupdate on|off|N — автопроверка раз в N часов, /updateurl <URL>\n"
        "/rollback — вернуть прошлую версию. Можно и просто прислать файл monitor.py\n"
        "/export — бэкап данных, /import BACKUP{...} — восстановить\n"
        "Тактический рукав ETH/LINK: проверка по закрытию дня UTC\n"
        "/digest — дайджест сейчас (авто каждые 4ч)\n"
        "--- каналы ---\n"
        "/tgset КЛЮЧ ЗНАЧЕНИЕ — api_id, api_hash, phone, digest_hour_utc, fetch_hours, enabled\n"
        "/tg_login → /tg_code 1-2-3-4-5 → /tg_folders → /tg_folder НОМЕР\n"
        "/feed — собрать и дать сводку сейчас\n"
        "/news SYM — что писали про монету за неделю\n"
        "/src [ID ВЕС] — источники и их веса\n"
        "/src add ID — подключить канал напрямую; или просто перешли мне пост из канала")


def handle(cfg, state, prices, text):
    t = text.strip()
    for name, cmd in BTN.items():
        if name in t and len(t) <= len(name) + 4:
            t = cmd
            break
    p = t.split()
    if not p:
        return None
    text = t
    if not p[0].startswith("/"):
        ans = ask_claude(cfg, text.strip(), prices, state)
        ans, _ = extract_trade(cfg, state, ans, prices)
        return ans
    cmd, a = p[0].lower().lstrip("/"), p[1:]
    try:
        if cmd == "status":
            return cmd_status(cfg, state, prices)
        if cmd == "set" and len(a) == 3:
            return cmd_set(cfg, a[0], a[1].lower(), a[2])
        if cmd == "add" and len(a) == 2:
            return cmd_add(cfg, a[0], a[1])
        if cmd == "del" and len(a) == 1:
            return cmd_del(cfg, a[0])
        if cmd == "pause" and len(a) == 1:
            return cmd_pause(cfg, a[0], True)
        if cmd == "resume" and len(a) == 1:
            return cmd_pause(cfg, a[0], False)
        if cmd == "trail" and len(a) in (1, 2):
            c = find_coin(cfg, a[0])
            pr = prices.get(c["coingecko_id"]) if c else None
            return cmd_trail(state, cfg, a[0], a[1] if len(a) == 2 else None, pr)
        if cmd == "untrail" and len(a) == 1:
            state.get("trail", {}).pop(a[0].upper(), None)
            save_json(STATE_FILE, state)
            return "Трейлинг " + a[0].upper() + " снят"
        if cmd == "regime":
            if a and a[0].lower() == "now":
                for al in daily_recompute(cfg, state, force=True):
                    send(cfg, al)
            return cmd_regime(cfg, state, prices)
        if cmd == "score":
            return score_regimes(state)
        if cmd == "pos":
            if len(a) == 2 and a[0].lower() == "ls":
                state.setdefault("pos", {})["ls_ok"] = a[1].lower() == "on"
                save_json(STATE_FILE, state)
                return "L/S " + ("включён" if a[1].lower() == "on" else "выключен")
            if a and a[0].lower() == "now":
                state.setdefault("pos", {})["t"] = 0
                for al in positioning_check(cfg, state):
                    send(cfg, al)
            return cmd_pos(cfg, state)
        if cmd == "market":
            return cmd_market(cfg, state, prices)
        if cmd == "swing":
            if a and a[0].lower() == "now":
                state.setdefault("swing", {"paper": [], "fired": {}})["t"] = 0
                als = swing_check(cfg, state, prices)
                return "\n\n".join(als) if als else "Сигналов сейчас нет"
            return cmd_swing(cfg, state, prices, " ".join(a))
        if cmd == "sscore":
            return cmd_sscore(state)
        if cmd == "drift" and len(a) == 1:
            cfg["drift_pct"] = float(a[0])
            save_json(CONFIG_FILE, cfg)
            return ("Порог авто-пересчёта уровней: " + a[0] +
                    "% движения от цены последнего пересчёта")
        if cmd in ("event", "events"):
            return cmd_events(cfg, " ".join(a))
        if cmd == "sold" and len(a) == 3:
            return cmd_sold(state, a[0], a[1], a[2])
        if cmd == "ask":
            ans = ask_claude(cfg, " ".join(a) if a else "Общий статус?",
                             prices, state)
            ans, _ = extract_trade(cfg, state, ans, prices)
            return ans
        if cmd == "digest":
            state["last_digest"] = 0
            return maybe_digest(cfg, state, prices)
        if cmd in ("menu", "start", "keyboard"):
            return "__KEYBOARD__Меню внизу экрана. Также работают: /ask ВОПРОС, " \
                   "/set, /trail, /qty, /sold — и просто текст или скрин"
        if cmd == "version":
            return ("Версия " + VERSION + ", монет " + str(len(cfg["coins"])) +
                    ", позиций " + str(len(cfg.get("holdings", {}))) +
                    "\nОбновление: /update (с GitHub) или пришли файл monitor.py")
        if cmd == "rollback":
            return "__RESTART__" + cmd_rollback(cfg)
        if cmd == "restart":
            return "__RESTART__\U0001F504 Перезапускаюсь..."
        if cmd == "ping":
            return "\U0001F3D3 Жив. Монет: " + str(len(cfg["coins"]))
        if cmd == "stats":
            return cmd_stats(state)
        if cmd == "portfolio":
            return cmd_portfolio73(cfg, state, prices)
        if cmd == "export":
            return cmd_export(cfg, state)
        if cmd == "import" and a:
            return cmd_import(cfg, state, text.split(None, 1)[1]
                              .replace("BACKUP", "", 1).strip())
        if cmd == "journal":
            return cmd_journal(state)
        if cmd == "update":
            return check_update(cfg, state, force=True) or \
                "Проверяю обновление..."
        if cmd == "updateurl" and len(a) == 1:
            return cmd_updateurl(cfg, a[0])
        if cmd == "autoupdate":
            return cmd_autoupdate(cfg, a[0].lower() if a else "")
        if cmd == "trade":
            return cmd_trade(cfg, state, a)
        if cmd == "confirm":
            return cmd_confirm(cfg, state)
        if cmd == "cancel":
            return cmd_cancel(state)
        if cmd == "undo":
            return cmd_undo(cfg, state)
        if cmd == "qty" and len(a) == 2:
            return cmd_qty(cfg, a[0], a[1])
        if cmd == "tgset" and len(a) == 2:
            return cmd_tgset(cfg, a[0], a[1])
        if cmd == "tg_login":
            return cmd_tg_login(cfg, state)
        if cmd == "tg_code" and a:
            return cmd_tg_code(cfg, state, " ".join(a))
        if cmd == "tg_pass" and a:
            return cmd_tg_pass(cfg, " ".join(a))
        if cmd == "tg_folders":
            return cmd_tg_folders(cfg, state)
        if cmd == "tg_folder" and len(a) == 1:
            return cmd_tg_folder(cfg, state, a[0])
        if cmd == "src":
            return cmd_src(cfg, " ".join(a))
        if cmd == "feed":
            return cmd_feed(cfg, state, prices)
        if cmd == "news" and len(a) == 1:
            return cmd_news(cfg, state, prices, a[0])
        if cmd == "plan":
            return cmd_plan(cfg, state, prices)
        if cmd == "coins":
            return "__COINS__Выбери монету:"
        if cmd == "card" and len(a) == 1:
            return cmd_card(cfg, state, prices, a[0])
        if cmd == "levels":
            if a and a[0].lower() == "apply":
                return cmd_levels_apply(cfg, state, True)
            if a and a[0].lower() in ("drop", "no"):
                return cmd_levels_apply(cfg, state, False)
            if a and a[0].lower() == "now":
                d = build_levels_proposal(cfg, prices)
                state["levels_proposal"] = d
                save_json(STATE_FILE, state)
                return ("Пересчёт готов по " + str(len(d)) +
                        " монетам. /levels — посмотреть, /levels apply — применить")
            return cmd_levels(cfg, state)
        if cmd == "bought" and len(a) == 2:
            return cmd_bought(cfg, state, prices, a[0], a[1])
        if cmd == "lpause" and len(a) == 1:
            return cmd_lpause(cfg, a[0], True)
        if cmd == "lresume" and len(a) == 1:
            return cmd_lpause(cfg, a[0], False)
        if cmd == "feedlast":
            posts = _recent(state, 24)
            if not posts:
                return "Свежих постов нет, собрать: /feed"
            return feed_digest(cfg, state, prices, posts)
        if cmd == "more":
            return ("\u2699\uFE0F Ещё:\n/journal — сделки\n/stats — статистика\n"
                    "/src — источники и веса\n/news SYM — что писали о монете\n"
                    "/feed — собрать каналы сейчас\n/status — уровни и цены\n"
                    "/bought SYM N — отметить транш\n/qty SYM N — поправить остаток\n"
                    "/lpause SYM, /lresume SYM — лестница\n/regime, /score, /pos, /sscore, /events\n/version, /ping")
    except (ValueError, KeyError) as e:
        return "Ошибка в команде: " + str(e)
    return HELP


def poll_commands(cfg, state, prices, wait=0):
    token = cfg["telegram"]["bot_token"]
    me = str(cfg["telegram"]["chat_id"])
    off = state.get("tg_offset", 0)
    resp = tg(token, "getUpdates", offset=off + 1, timeout=int(wait), limit=10)
    if not resp or not resp.get("ok"):
        return
    for u in resp["result"]:
        state["tg_offset"] = u["update_id"]
        cq = u.get("callback_query")
        if cq:
            data = cq.get("data", "")
            tg(token, "answerCallbackQuery", callback_query_id=cq["id"])
            if str((cq.get("message") or {}).get("chat", {}).get("id")) == me \
                    and data.startswith("card:"):
                send(cfg, cmd_card(cfg, state, prices, data.split(":", 1)[1]))
            continue
        msg = u.get("message") or {}
        if str(msg.get("chat", {}).get("id")) != me:
            continue
        doc = msg.get("document")
        if doc:
            name = (doc.get("file_name") or "").lower()
            raw = tg_download_file(token, doc["file_id"])
            if not raw:
                send(cfg, "Не смог скачать файл")
                continue
            if name.endswith(".py"):
                txt, ok = apply_code_update(cfg, raw)
            elif name.endswith(".json"):
                txt, ok = apply_config_update(cfg, raw)
            elif name.endswith(".txt") and "context" in name:
                try:
                    text = raw.decode("utf-8")
                    if len(text) < 500:
                        raise ValueError("слишком короткий")
                    _sh.copy(str(CONTEXT_FILE), str(BASE / "context.bak.txt")) \
                        if os.path.exists(str(CONTEXT_FILE)) else None
                    CONTEXT_FILE.write_text(text, encoding="utf-8")
                    txt, ok = ("\u2705 context.txt обновлён (" + str(len(text)) +
                               " симв.), перезапуск не нужен", False)
                except Exception as e:
                    txt, ok = ("\u274C context.txt не принят: " + str(e), False)
            else:
                txt, ok = ("Пришли monitor.py, config.json или context.txt", False)
            state["tg_offset"] = u["update_id"]
            save_json(STATE_FILE, state)
            send(cfg, txt)
            if ok:
                restart_now()
            continue
        fwd = (msg.get("forward_from_chat") or
               (msg.get("forward_origin") or {}).get("chat"))
        if fwd and fwd.get("id"):
            fid = str(fwd["id"]).replace("-100", "", 1)
            fname = fwd.get("title") or fid
            r = cfg.setdefault("tg_reader", {})
            srcs = r.setdefault("sources", [])
            if any(s["id"] == fid for s in srcs):
                send(cfg, "Канал «" + fname + "» уже подключён")
            else:
                srcs.append({"id": fid, "title": fname})
                r["enabled"] = True
                save_json(CONFIG_FILE, cfg)
                send(cfg, "Подключил канал «" + fname + "» (" + fid + ")\n"
                     "Вес: /src " + fid + " 1.0")
            continue
        photos = msg.get("photo")
        if photos:
            fid = photos[-1]["file_id"]
            img = tg_download_photo(token, fid)
            if img:
                send(cfg, analyze_trade_photo(cfg, state, img,
                                              msg.get("caption", "")))
            else:
                send(cfg, "Не смог скачать фото, пришли ещё раз")
            continue
        ans = handle(cfg, state, prices, msg.get("text", ""))
        if ans:
            if ans.startswith("__COINS__"):
                tg(cfg["telegram"]["bot_token"], "sendMessage",
                   chat_id=cfg["telegram"]["chat_id"],
                   text=ans[len("__COINS__"):],
                   reply_markup=coins_markup())
            elif ans.startswith("__KEYBOARD__"):
                send(cfg, ans[len("__KEYBOARD__"):], keyboard=True)
            elif ans.startswith("__RESTART__"):
                state["tg_offset"] = u["update_id"]
                save_json(STATE_FILE, state)
                send(cfg, ans[len("__RESTART__"):])
                restart_now()
            else:
                send(cfg, ans)
    save_json(STATE_FILE, state)




# ---------- техданные: RSI и структурные уровни ----------

def fetch_ohlc(coin_id, days=30):
    url = ("https://api.coingecko.com/api/v3/coins/" + coin_id +
           "/ohlc?vs_currency=usd&days=" + str(days))
    req = urllib.request.Request(url, headers={"User-Agent": "cm/4.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())  # [[ts,o,h,l,c],...]


def calc_rsi(closes, period=14):
    if len(closes) < period + 1:
        return None
    gains, losses = 0.0, 0.0
    for i in range(1, period + 1):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    ag, al = gains / period, losses / period
    for i in range(period + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * (period - 1) + max(d, 0)) / period
        al = (al * (period - 1) + max(-d, 0)) / period
    if al == 0:
        return 100.0
    return round(100 - 100 / (1 + ag / al), 1)


def tech_stats(cfg, state, max_age=10800):
    """Кэш техданных: RSI14(4h), хай/лоу 30д и 7д. Обновление раз в час."""
    ts = state.get("tech", {})
    if ts.get("t", 0) > time.time() - max_age:
        return ts.get("data", {})
    data = {}
    for c in cfg["coins"]:
        try:
            ohlc = fetch_ohlc(c["coingecko_id"])
            closes = [x[4] for x in ohlc]
            highs = [x[2] for x in ohlc]
            lows = [x[3] for x in ohlc]
            last = closes[-1]
            h30, l30 = max(highs), min(lows)
            h7 = max(highs[-42:])  # 42 свечи по 4ч = 7 дней
            l7 = min(lows[-42:])
            data[c["symbol"]] = {
                "rsi": calc_rsi(closes),
                "h30": h30, "l30": l30, "h7": h7, "l7": l7,
                "from_h30": round((last / h30 - 1) * 100, 1),
                "from_h7": round((last / h7 - 1) * 100, 1)}
            time.sleep(0.4)
        except Exception as e:
            print("[tech]", c["symbol"], e)
    state["tech"] = {"t": time.time(), "data": data}
    save_json(STATE_FILE, state)
    return data

# ---------- ИИ-слой ----------

CONTEXT_FILE = BASE / "context.txt"
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"


def ask_claude(cfg, question, prices, state, max_tokens=1200):
    api_key = cfg.get("anthropic", {}).get("api_key")
    if not api_key:
        return "ИИ не настроен (нет api_key)"
    try:
        context = CONTEXT_FILE.read_text(encoding="utf-8")
    except Exception:
        context = "Ты крипто-ассистент. Отвечай кратко, по-русски."
    lines = []
    for c in cfg["coins"]:
        p = prices.get(c["coingecko_id"])
        lv = "; ".join(l["type"] + ("↑" if l["direction"] == "above" else "↓") +
                       fmt(l["price"]) for l in c.get("levels", []))
        lines.append(c["symbol"] + " $" + (fmt(p) if p else "?") +
                     (" [пауза]" if c.get("paused") else "") +
                     ((" | " + lv) if lv else ""))
    h = cfg.get("holdings", {})
    groups = cfg.get("groups", {})
    hl, sell_left = [], []
    for sym, q in sorted(h.items()):
        cid = ({c["symbol"]: c["coingecko_id"] for c in cfg["coins"]}
               | cfg.get("extra_ids", {})).get(sym)
        p = prices.get(cid) if cid else None
        usd = (" ~$" + str(round(float(q) * p))) if p else ""
        g = groups.get(sym, "sell" if sym != "USDT" else "cash")
        hl.append(sym + ": " + fmt(float(q)) + usd + " [" + g + "]")
        if g == "sell" and p and float(q) * p > 50:
            sell_left.append(sym + " ~$" + str(round(float(q) * p)))
    tech = tech_stats(cfg, state)
    tlines = []
    for sym, t in tech.items():
        tlines.append(sym + ": RSI14(4h)=" + str(t["rsi"]) +
                      ", от хая 7д " + str(t["from_h7"]) + "%" +
                      ", от хая 30д " + str(t["from_h30"]) + "%" +
                      ", лоу 7д $" + fmt(t["l7"]) + ", хай 7д $" + fmt(t["h7"]))
    j = state.get("journal", [])[-10:]
    jt = "\n".join(e["t"][:16] + " " + e["sym"] + " -" + str(e["pct"]) +
                    "% @ $" + fmt(e["price"]) for e in j) or "пусто"
    tr = state.get("trail", {})
    trt = "; ".join(s + " -" + str(v["pct"]) + "% max $" + fmt(v["max"])
                    for s, v in tr.items()) or "нет"
    user = ("ФАКТИЧЕСКИЕ ОСТАТКИ СЕЙЧАС (это истина, игнорируй любые прошлые "
            "списки позиций):\n" + "\n".join(hl) +
            "\n\nЕЩЁ НЕ ПРОДАНО из плана выхода: " +
            (", ".join(sell_left) if sell_left else "ничего — план выполнен") +
            "\n\nЖИВЫЕ ЦЕНЫ И УРОВНИ:\n" + "\n".join(lines) +
            "\n\nТЕХДАННЫЕ (RSI, структурные экстремумы):\n" +
            ("\n".join(tlines) if tlines else "нет") +
            "\n\nЖУРНАЛ ПРОДАЖ:\n" + jt + "\nТРЕЙЛИНГИ: " + trt +
            "\n\n" + ai_market_block(cfg, state) +
            "\n\nСООБЩЕНИЕ ПОЛЬЗОВАТЕЛЯ: " + question +
            "\n\nВАЖНО: если пользователь сообщает об УЖЕ ИСПОЛНЕННОЙ сделке "
            "(например «продал APT 2143 по 0.615», «скинул весь TWT», "
            "«вышел из MNT»), то ПЕРВОЙ строкой ответа выведи строго: "
            "TRADE:{\"symbol\":\"APT\",\"qty\":2143,\"price\":0.615,"
            "\"got_symbol\":\"USDT\"} — подставив реальные значения. "
            "ПОКУПКА («купил AAVE на 1000», «взял 7 AAVE по 143»): symbol=USDT, "
            "qty=потрачено USDT, price=1, got_symbol=купленная монета, "
            "got_qty=количество, если названо. Если "
            "количество не названо, но сказано «весь/всё» — возьми остаток из "
            "фактических остатков. Если цена не названа — возьми текущую "
            "рыночную из данных выше. Затем с новой строки обычный краткий "
            "ответ. Если сообщение НЕ о совершённой сделке — строку TRADE не "
            "выводи вообще.")
    body = json.dumps({"model": cfg["anthropic"].get("model", "claude-haiku-4-5"),
                       "max_tokens": 500, "system": context,
                       "messages": [{"role": "user", "content": user}]}).encode()
    req = urllib.request.Request(ANTHROPIC_URL, data=body, headers={
        "x-api-key": api_key, "anthropic-version": "2023-06-01",
        "content-type": "application/json"})
    def _call(model_name):
        b = json.dumps({"model": model_name, "max_tokens": max_tokens,
                        "system": context,
                        "messages": [{"role": "user", "content": user}]}).encode()
        rq = urllib.request.Request(ANTHROPIC_URL, data=b, headers={
            "x-api-key": api_key, "anthropic-version": "2023-06-01",
            "content-type": "application/json"})
        with urllib.request.urlopen(rq, timeout=120) as r:
            d = json.loads(r.read().decode())
        out = "".join(x.get("text", "") for x in d.get("content", []))
        if d.get("stop_reason") == "max_tokens":
            out += "\n\n[обрезано. Спроси конкретнее: например «совет по TWT и APT»]"
        print("[ai]", model_name, d.get("stop_reason"), len(out), flush=True)
        return out

    primary = cfg["anthropic"].get("model", "claude-sonnet-5")
    fallback = cfg["anthropic"].get("fallback_model",
                                    "claude-haiku-4-5-20251001")
    try:
        out = _call(primary)
        return out or "Пустой ответ ИИ"
    except Exception as e:
        detail = ""
        try:
            detail = e.read().decode()[:300]
        except Exception:
            detail = str(e)
        print("[ai] primary fail:", detail, flush=True)
        try:
            out = _call(fallback)
            return (out or "Пустой ответ") + "\n\n(ответ на резервной модели, " \
                   + primary + " не ответила)"
        except Exception as e2:
            d2 = ""
            try:
                d2 = e2.read().decode()[:300]
            except Exception:
                d2 = str(e2)
            return ("\u26A0\uFE0F ИИ недоступен.\n" + primary + ": " +
                    detail[:200] + "\n" + fallback + ": " + d2[:200])


def maybe_digest(cfg, state, prices):
    period = cfg.get("digest_hours", 4) * 3600
    last = state.get("last_digest", 0)
    now_ts = time.time()
    if now_ts - last < period:
        return None
    state["last_digest"] = now_ts
    save_json(STATE_FILE, state)
    return ask_claude(cfg, "Дай дайджест по портфелю. ЖЁСТКО не длиннее 15 строк, "
                      "коротко, без вступлений: 1) где цены относительно "
                      "уровней (только важное, в процентах до уровня), "
                      "2) что требует действия прямо сейчас, "
                      "3) одна строка по неисполненным продажам из плана.",
                      prices, state, max_tokens=3000)


import base64 as _b64

def tg_download_photo(token, file_id):
    r = tg(token, "getFile", file_id=file_id)
    if not r or not r.get("ok"):
        return None
    path = r["result"]["file_path"]
    url = "https://api.telegram.org/file/bot" + token + "/" + path
    with urllib.request.urlopen(url, timeout=30) as resp:
        return _b64.b64encode(resp.read()).decode()


def analyze_trade_photo(cfg, state, img_b64, caption=""):
    api_key = cfg.get("anthropic", {}).get("api_key")
    if not api_key:
        return "ИИ не настроен"
    prompt = ("Скриншот из криптокошелька (SafePal и подобные). Извлеки ТОЛЬКО "
              "то, что реально написано. ЗАПРЕЩЕНО додумывать числа: чего нет "
              "на экране — null.\n"
              "ГЛАВНОЕ ПРАВИЛО — НАПРАВЛЕНИЕ ОПРЕДЕЛЯЕТСЯ ЗНАКОМ И ЗАГОЛОВКОМ:\n"
              "\u2022 строка с МИНУСОМ («-1000 USDT») или блок под заголовком "
              "«Отправить»/«Отправлено»/«Send» = ОТДАЛ \u2192 sent_symbol/sent_qty\n"
              "\u2022 строка с ПЛЮСОМ («+0.3686438 ETH») или блок под заголовком "
              "«Получить»/«Получено»/«Receive» = ПОЛУЧИЛ \u2192 got_symbol/got_qty\n"
              "Никогда не меняй половины местами и не решай направление по тикеру "
              "(USDT может быть в любой половине). Знак и заголовок — "
              "единственный источник истины. Комиссию сети в qty НЕ включай.\n"
              "ТИП 1 — обмен, на экране ОБЕ половины:\n"
              "{\"type\":\"trade\",\"ok\":true,\"sent_symbol\":\"USDT\","
              "\"sent_qty\":1000,\"got_symbol\":\"ETH\",\"got_qty\":0.3686438,"
              "\"rate\":null,\"usd\":null}\n"
              "ТИП 1б — видна ТОЛЬКО ОДНА половина, второй монеты на экране НЕТ:\n"
              "  только минус \u2192 {\"type\":\"trade\",\"ok\":true,"
              "\"sent_symbol\":\"APT\",\"sent_qty\":2143.5,"
              "\"got_symbol\":null,\"got_qty\":null,\"rate\":null,\"usd\":null}\n"
              "  только плюс  \u2192 {\"type\":\"trade\",\"ok\":true,"
              "\"sent_symbol\":null,\"sent_qty\":null,"
              "\"got_symbol\":\"ONDO\",\"got_qty\":903.50976,"
              "\"rate\":null,\"usd\":null}\n"
              "НЕ подставляй USDT во вторую половину, если её нет на экране — "
              "оставь null, бот спросит отдельно.\n"
              "ТИП 2 — список активов портфеля (несколько монет с балансами): "
              "{\"type\":\"portfolio\",\"ok\":true,\"assets\":"
              "[{\"symbol\":\"USDT\",\"qty\":10378.211},"
              "{\"symbol\":\"APT\",\"qty\":4287.0199}]} — перечисли ВСЕ "
              "видимые монеты с их количеством (количество — крупное число "
              "справа, не сумма в долларах). Одинаковые тикеры в разных сетях "
              "(ETH ERC20 и ETH zkSync) СУММИРУЙ в одну запись.\n"
              "Если не то и не другое: {\"ok\":false,\"reason\":\"...\"}. "
              "Подпись: " + caption)
    body = json.dumps({
        "model": cfg["anthropic"].get("model", "claude-sonnet-5"),
        "max_tokens": 400,
        "messages": [{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64",
             "media_type": "image/jpeg", "data": img_b64}},
            {"type": "text", "text": prompt}]}]}).encode()
    req = urllib.request.Request(ANTHROPIC_URL, data=body, headers={
        "x-api-key": api_key, "anthropic-version": "2023-06-01",
        "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            data = json.loads(r.read().decode())
        txt = "".join(b.get("text", "") for b in data.get("content", []))
        txt = txt.replace("```json", "").replace("```", "").strip()
        d = json.loads(txt)
    except Exception as e:
        det = ""
        try:
            det = e.read().decode()[:250]
        except Exception:
            det = str(e)
        print("[vision]", det, flush=True)
        return "Не смог разобрать скрин: " + det[:250]
    if not d.get("ok"):
        return "На скрине не вижу ни сделки, ни портфеля: " + \
               str(d.get("reason", "?"))
    if d.get("type") == "portfolio":
        return apply_portfolio_snapshot(cfg, d.get("assets") or [])
    # старые ключи symbol/qty = отданная половина
    sent_sym = _up(d.get("sent_symbol") or d.get("symbol"))
    sent_qty = d.get("sent_qty") if d.get("sent_qty") is not None else d.get("qty")
    got_sym = _up(d.get("got_symbol"))
    got_qty = d.get("got_qty")
    return record_trade(cfg, state, sent_sym, sent_qty, got_sym, got_qty,
                        d.get("usd"), d.get("rate"), src="скрин")


def cmd_stats(state):
    j = state.get("journal", [])
    if not j:
        return "Журнал пуст — статистики пока нет"
    agg = {}
    total_usd = 0.0
    for e in j:
        s = agg.setdefault(e["sym"], {"n": 0, "usd": 0.0, "prices": []})
        s["n"] += 1
        if e.get("usd"):
            s["usd"] += float(e["usd"])
            total_usd += float(e["usd"])
        s.setdefault("got", set()).add(e.get("got_sym", "USDT"))
        if e.get("price"):
            s["prices"].append(float(e["price"]))
    out = ["<b>Статистика продаж</b>"]
    for sym, s in agg.items():
        avg = sum(s["prices"]) / len(s["prices"]) if s["prices"] else 0
        out.append(sym + ": " + str(s["n"]) + " сделок, $" +
                   str(round(s["usd"], 2)) + ", ср.цена $" + fmt(avg))
    out.append("Итого собрано: $" + str(round(total_usd, 2)) + " USDT")
    return "\n".join(out)



def maybe_heartbeat(cfg, state):
    period = cfg.get("heartbeat_hours", 24) * 3600
    if time.time() - state.get("last_hb", 0) < period:
        return None
    state["last_hb"] = time.time()
    save_json(STATE_FILE, state)
    up_h = round((time.time() - state.get("started", time.time())) / 3600, 1)
    return ("\U0001F493 Жив. Монет: " + str(len(cfg["coins"])) +
            ", аптайм " + str(up_h) + "ч, журнал: " +
            str(len(state.get("journal", []))) + " записей")

# ---------- чтение Telegram-каналов (Telethon) ----------

import os as _os
import sys as _sys
import subprocess as _sp
import asyncio as _aio

SESSION_PATH = str(BASE / "tgreader")


def ensure_telethon():
    """Ставит telethon при первом запуске: бот сам себя дооснащает."""
    try:
        import telethon
        return telethon
    except ImportError:
        pass
    tries = (["pip3", "install", "--break-system-packages", "telethon"],
             ["pip3", "install", "telethon"],
             [_sys.executable, "-m", "pip", "install",
              "--break-system-packages", "telethon"])
    for args in tries:
        try:
            r = _sp.run(args, capture_output=True, timeout=600)
            print("[telethon]", args[0], r.returncode, flush=True)
            if r.returncode == 0:
                break
        except Exception as e:
            print("[telethon]", e, flush=True)
    try:
        import telethon
        return telethon
    except ImportError:
        return None


def _run(coro):
    loop = _aio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        try:
            loop.run_until_complete(loop.shutdown_asyncgens())
        except Exception:
            pass
        loop.close()


def _client(cfg):
    if not ensure_telethon():
        return None
    from telethon import TelegramClient
    r = cfg.get("tg_reader", {})
    if not r.get("api_id") or not r.get("api_hash"):
        return None
    return TelegramClient(SESSION_PATH, int(r["api_id"]), str(r["api_hash"]))


def cmd_tgset(cfg, key, value):
    key = key.lower()
    if key not in ("api_id", "api_hash", "phone", "digest_hour_utc",
                   "fetch_hours", "enabled"):
        return ("Можно: api_id, api_hash, phone, digest_hour_utc, "
                "fetch_hours, enabled")
    r = cfg.setdefault("tg_reader", {})
    if key in ("digest_hour_utc", "fetch_hours"):
        r[key] = int(value)
    elif key == "enabled":
        r[key] = value.lower() in ("1", "on", "да", "true", "yes")
    else:
        r[key] = value
    save_json(CONFIG_FILE, cfg)
    shown = value if key != "api_hash" else (value[:6] + "...")
    return "tg_reader." + key + " = " + str(shown)


def cmd_tg_login(cfg, state):
    cl = _client(cfg)
    if cl is None:
        return ("Не готово: нет telethon или не заданы api_id/api_hash.\n"
                "Сделай: /tgset api_id ЧИСЛО, /tgset api_hash СТРОКА, "
                "/tgset phone +7...")
    phone = cfg.get("tg_reader", {}).get("phone")
    if not phone:
        return "Сначала /tgset phone +79001234567"

    async def go():
        await cl.connect()
        try:
            if await cl.is_user_authorized():
                return "Уже авторизован. Дальше: /tg_folders"
            sent = await cl.send_code_request(phone)
            state["tg_code_hash"] = sent.phone_code_hash
            save_json(STATE_FILE, state)
            return ("Код отправлен в твой Telegram (чат «Telegram»).\n"
                    "Пришли его С ДЕФИСАМИ, например: /tg_code 1-2-3-4-5\n"
                    "Дефисы обязательны: Telegram отменяет код, если он "
                    "отправлен в чате сплошными цифрами.")
        finally:
            await cl.disconnect()
    try:
        return _run(go())
    except Exception as e:
        return "Ошибка входа: " + type(e).__name__ + " " + str(e)[:200]


def cmd_tg_code(cfg, state, raw):
    cl = _client(cfg)
    if cl is None:
        return "Сначала /tgset api_id и api_hash"
    code = "".join(ch for ch in raw if ch.isdigit())
    if not code:
        return "Не вижу цифр. Формат: /tg_code 1-2-3-4-5"
    phone = cfg.get("tg_reader", {}).get("phone")
    h = state.get("tg_code_hash")

    async def go():
        await cl.connect()
        try:
            await cl.sign_in(phone=phone, code=code, phone_code_hash=h)
            return "Вход выполнен. Дальше: /tg_folders"
        except Exception as e:
            name = type(e).__name__
            if "SessionPasswordNeeded" in name:
                return ("Включена двухфакторная защита. Пришли облачный "
                        "пароль: /tg_pass ПАРОЛЬ (потом удали это сообщение "
                        "из чата)")
            if "PhoneCodeInvalid" in name or "PhoneCodeExpired" in name:
                return "Код не принят или истёк. Начни заново: /tg_login"
            return "Не вышло: " + name + " " + str(e)[:150]
        finally:
            await cl.disconnect()
    try:
        return _run(go())
    except Exception as e:
        return "Ошибка: " + type(e).__name__ + " " + str(e)[:200]


def cmd_tg_pass(cfg, pwd):
    cl = _client(cfg)
    if cl is None:
        return "Сначала /tgset api_id и api_hash"

    async def go():
        await cl.connect()
        try:
            await cl.sign_in(password=pwd)
            return ("Вход выполнен. Удали сообщение с паролем из чата.\n"
                    "Дальше: /tg_folders")
        except Exception as e:
            return "Пароль не принят: " + type(e).__name__
        finally:
            await cl.disconnect()
    try:
        return _run(go())
    except Exception as e:
        return "Ошибка: " + type(e).__name__ + " " + str(e)[:200]


def _folder_title(f):
    t = getattr(f, "title", "")
    t = getattr(t, "text", t)
    return str(t) if t else "(без названия)"


def cmd_tg_folders(cfg, state):
    cl = _client(cfg)
    if cl is None:
        return "Сначала /tgset api_id и api_hash"

    async def go():
        await cl.connect()
        try:
            if not await cl.is_user_authorized():
                return "Не авторизован, начни с /tg_login"
            from telethon.tl.functions.messages import GetDialogFiltersRequest
            res = await cl(GetDialogFiltersRequest())
            filters = getattr(res, "filters", res)
            out, lines = [], []
            for f in filters:
                fid = getattr(f, "id", 0)
                peers = getattr(f, "include_peers", None)
                if not fid or peers is None:
                    continue
                out.append({"id": int(fid), "title": _folder_title(f),
                            "n": len(peers)})
            state["tg_folders"] = out
            save_json(STATE_FILE, state)
            for i, o in enumerate(out, 1):
                lines.append(str(i) + ") " + o["title"] +
                             " — чатов: " + str(o["n"]))
            if not lines:
                return "Папок не нашёл. Создай папку в Telegram и повтори."
            return ("Твои папки:\n" + "\n".join(lines) +
                    "\n\nВыбери номер: /tg_folder 1")
        finally:
            await cl.disconnect()
    try:
        return _run(go())
    except Exception as e:
        return "Ошибка: " + type(e).__name__ + " " + str(e)[:200]


def cmd_tg_folder(cfg, state, num):
    cl = _client(cfg)
    if cl is None:
        return "Сначала /tgset api_id и api_hash"
    folders = state.get("tg_folders") or []
    try:
        pick = folders[int(num) - 1]
    except Exception:
        return "Сначала /tg_folders, потом /tg_folder НОМЕР"

    async def go():
        await cl.connect()
        try:
            from telethon.tl.functions.messages import GetDialogFiltersRequest
            res = await cl(GetDialogFiltersRequest())
            filters = getattr(res, "filters", res)
            target = None
            for f in filters:
                if int(getattr(f, "id", 0) or 0) == int(pick["id"]):
                    target = f
                    break
            if target is None:
                return "Папка пропала, сделай /tg_folders заново"
            srcs = []
            for p in (getattr(target, "include_peers", None) or []):
                try:
                    ent = await cl.get_entity(p)
                except Exception as e:
                    print("[feed] peer", e, flush=True)
                    continue
                title = getattr(ent, "title", None) or \
                    getattr(ent, "username", None) or str(ent.id)
                srcs.append({"id": str(ent.id), "title": str(title)})
            r = cfg.setdefault("tg_reader", {})
            r["folder_id"] = int(pick["id"])
            r["folder_title"] = pick["title"]
            r["sources"] = srcs
            r.setdefault("weights", {"default": 0.5})
            r["enabled"] = True
            save_json(CONFIG_FILE, cfg)
            return ("Папка «" + pick["title"] + "» подключена. Источники:\n" +
                    "\n".join(s["title"] + " (" + s["id"] + ")" for s in srcs) +
                    "\n\nВеса: /src. Собрать сейчас: /feed")
        finally:
            await cl.disconnect()
    try:
        return _run(go())
    except Exception as e:
        return "Ошибка: " + type(e).__name__ + " " + str(e)[:200]


def cmd_src_add(cfg, ident, title):
    """Подключает канал напрямую по ID или @имени, минуя папку."""
    cl = _client(cfg)
    if cl is None:
        return "Сначала /tgset api_id и api_hash"
    raw = ident.strip().lstrip("@")
    key = int(raw) if raw.lstrip("-").isdigit() else ident.strip()

    async def go():
        await cl.connect()
        try:
            if not await cl.is_user_authorized():
                return "Не авторизован, сделай /tg_login"
            ent = None
            tries = [key]
            if isinstance(key, int):
                tries += [int("-100" + str(key)), -key]
            for t in tries:
                try:
                    ent = await cl.get_entity(t)
                    break
                except Exception as e:
                    print("[src add]", t, type(e).__name__, flush=True)
            if ent is None:
                async for d in cl.iter_dialogs():
                    did = str(abs(getattr(d, "id", 0)))
                    if did.endswith(str(key)) or \
                            (title and title.lower() in
                             str(getattr(d, "name", "")).lower()):
                        ent = d.entity
                        break
            if ent is None:
                return ("Не нашёл канал. Открой его, перешли мне любой пост "
                        "из него — подключу по пересылке.")
            name = title or getattr(ent, "title", None) or str(ent.id)
            r = cfg.setdefault("tg_reader", {})
            srcs = r.setdefault("sources", [])
            if any(s["id"] == str(ent.id) for s in srcs):
                return "Уже подключён: " + str(name)
            srcs.append({"id": str(ent.id), "title": str(name)})
            r["enabled"] = True
            save_json(CONFIG_FILE, cfg)
            return ("Подключён: " + str(name) + " (" + str(ent.id) + ")\n"
                    "Вес: /src " + str(ent.id) + " 1.0")
        finally:
            await cl.disconnect()
    try:
        return _run(go())
    except Exception as e:
        return "Ошибка: " + type(e).__name__ + " " + str(e)[:200]


def cmd_src_del(cfg, ident):
    r = cfg.setdefault("tg_reader", {})
    srcs = r.get("sources", [])
    before = len(srcs)
    r["sources"] = [s for s in srcs
                    if s["id"] != ident.strip() and
                    ident.strip().lower() not in s.get("title", "").lower()]
    save_json(CONFIG_FILE, cfg)
    return "Удалено источников: " + str(before - len(r["sources"]))


def cmd_src(cfg, arg):
    r = cfg.setdefault("tg_reader", {})
    w = r.setdefault("weights", {"default": 0.5})
    if arg:
        p = arg.split()
        if p[0].lower() == "add" and len(p) >= 2:
            return cmd_src_add(cfg, p[1], " ".join(p[2:]))
        if p[0].lower() in ("del", "rm") and len(p) >= 2:
            return cmd_src_del(cfg, " ".join(p[1:]))
        if len(p) != 2:
            return ("Формат:\n/src ID ВЕС\n/src ID:ТЕМА ВЕС\n"
                    "/src add ID [НАЗВАНИЕ] — подключить канал\n"
                    "/src del ID — отключить")
        try:
            w[p[0]] = float(p[1].replace(",", "."))
        except ValueError:
            return "Вес — число, например 1.0"
        save_json(CONFIG_FILE, cfg)
    lines = [s["title"] + " — " + s["id"] + " — вес " +
             str(w.get(s["id"], w.get("default", 0.5)))
             for s in r.get("sources", [])]
    extra = [k + " = " + str(v) for k, v in w.items() if ":" in k]
    return ("Источники:\n" + ("\n".join(lines) or "нет") +
            ("\n\nВеса по веткам:\n" + "\n".join(extra) if extra else "") +
            "\n\nИзменить: /src ID ВЕС")


def _weight(cfg, p):
    w = cfg.get("tg_reader", {}).get("weights", {})
    key = p.get("src", "") + ":" + str(p.get("topic", 0))
    if key in w:
        return float(w[key])
    if p.get("src") in w:
        return float(w[p["src"]])
    return float(w.get("default", 0.5))


def feed_fetch(cfg, state):
    """Забирает новые посты из подключённых каналов. Возвращает их число."""
    r = cfg.get("tg_reader", {})
    srcs = r.get("sources") or []
    if not srcs:
        return 0
    cl = _client(cfg)
    if cl is None:
        return 0
    limit = int(r.get("per_source_limit", 30))

    async def go():
        await cl.connect()
        try:
            if not await cl.is_user_authorized():
                return -1
            seen = state.setdefault("feed_last", {})
            posts = state.setdefault("feed", [])
            got = 0
            for s in srcs:
                try:
                    ent = await cl.get_entity(int(s["id"]))
                except Exception as e:
                    print("[feed] entity", s.get("id"), e, flush=True)
                    continue
                last = int(seen.get(str(s["id"]), 0))
                batch = []
                try:
                    async for m in cl.iter_messages(
                            ent, limit=limit,
                            min_id=last if last else 0):
                        txt = m.message or ""
                        if len(txt) < 40:
                            continue
                        topic = 0
                        rt = getattr(m, "reply_to", None)
                        if rt is not None:
                            topic = (getattr(rt, "reply_to_top_id", None) or
                                     getattr(rt, "reply_to_msg_id", 0) or 0)
                        batch.append({
                            "src": str(s["id"]), "chan": s.get("title", ""),
                            "topic": int(topic or 0), "mid": int(m.id),
                            "t": m.date.astimezone(timezone.utc)
                                  .strftime("%Y-%m-%d %H:%M"),
                            "text": txt[:1500]})
                except Exception as e:
                    print("[feed] iter", s.get("id"), e, flush=True)
                    continue
                if batch:
                    seen[str(s["id"])] = max(b["mid"] for b in batch)
                    posts.extend(reversed(batch))
                    got += len(batch)
            if len(posts) > 300:
                del posts[:len(posts) - 300]
            save_json(STATE_FILE, state)
            return got
        finally:
            await cl.disconnect()
    try:
        return _run(go())
    except Exception as e:
        print("[feed] fetch", e, flush=True)
        return 0


def maybe_feed(cfg, state):
    r = cfg.get("tg_reader", {})
    if not r.get("enabled") or not r.get("sources"):
        return None
    period = float(r.get("fetch_hours", 1)) * 3600
    if time.time() - float(state.get("feed_run", 0)) < period:
        return None
    state["feed_run"] = time.time()
    n = feed_fetch(cfg, state)
    if n == -1:
        return "\u26A0\uFE0F Сессия Telegram слетела, нужен повторный /tg_login"
    print("[feed] новых постов:", n, flush=True)
    return None


def _recent(state, hours):
    edge = (datetime.now(timezone.utc) -
            timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M")
    return [p for p in state.get("feed", []) if p.get("t", "") >= edge]


def _posts_block(cfg, posts, cap=25):
    posts = sorted(posts, key=lambda p: (-_weight(cfg, p), p.get("t", "")))
    out = []
    for p in posts[:cap]:
        out.append("[" + p.get("t", "") + " | " + p.get("chan", "") +
                   " | вес " + str(_weight(cfg, p)) + "]\n" +
                   p.get("text", "")[:900])
    return "\n\n".join(out)


def cmd_feed(cfg, state, prices):
    n = feed_fetch(cfg, state)
    if n == -1:
        return "Сессия слетела, сделай /tg_login"
    posts = _recent(state, 24)
    if not posts:
        return "Новых постов за сутки нет (собрано сейчас: " + str(n) + ")"
    return feed_digest(cfg, state, prices, posts)


def feed_digest(cfg, state, prices, posts):
    ctx = ai_market_block(cfg, state)
    q = ("КОНТЕКСТ ОТ БОТА (это факты, они важнее постов):\n" + ctx +
         "\n\nНиже посты из аналитических каналов за последние сутки. "
         "Вес 1.0 — источник приоритетный, его выводы важнее; вес 0.5 — "
         "второстепенный, брать только факты. Сделай утреннюю сводку строго "
         "по форме и не длиннее 18 строк:\n"
         "1) РЕЖИМ РЫНКА: бык / нейтрально / пауза — одна строка с причиной.\n"
         "2) ПО НАШИМ МОНЕТАМ: только те, о которых реально что-то сказано, "
         "по строке на монету.\n"
         "3) РИСКИ: разлоки и события из КОНТЕКСТА ОТ БОТА обязательно, плюс из постов.\n"
         "4) ЧТО ТРЕБУЕТ РЕШЕНИЯ СЕГОДНЯ: до трёх пунктов с ценами.\n"
         "Не пересказывай посты целиком, не цитируй дословно, противоречия "
         "между источниками называй прямо.\n\nПОСТЫ:\n" +
         _posts_block(cfg, posts))
    return ask_claude(cfg, q, prices, state, max_tokens=2500)


def maybe_feed_digest(cfg, state, prices):
    r = cfg.get("tg_reader", {})
    if not r.get("enabled") or not r.get("sources"):
        return None
    now = datetime.now(timezone.utc)
    day = now.strftime("%Y-%m-%d")
    if state.get("feed_digest_day") == day:
        return None
    if now.hour < int(r.get("digest_hour_utc", 6)):
        return None
    posts = _recent(state, 24)
    state["feed_digest_day"] = day
    save_json(STATE_FILE, state)
    if not posts:
        return None
    return feed_digest(cfg, state, prices, posts)


def cmd_news(cfg, state, prices, sym):
    sym = sym.upper()
    hits = []
    for p in _recent(state, 168):
        t = p.get("text", "").upper()
        if sym in t:
            hits.append(p)
    if not hits:
        return "За неделю упоминаний " + sym + " в каналах нет"
    q = ("Собери, что за неделю писали про " + sym + " в каналах. "
         "Не длиннее 12 строк: суть, конкретные цифры и уровни, кто что "
         "утверждает, противоречия. Без пересказа целиком.\n\nПОСТЫ:\n" +
         _posts_block(cfg, hits, cap=15))
    return ask_claude(cfg, q, prices, state, max_tokens=1800)


# ---------- v7.3: портфель 14 монет, лестницы, кнопки ----------

CG_MARKETS = "https://api.coingecko.com/api/v3/coins/markets"

TARGETS = {"ETH": 18, "LINK": 8, "HYPE": 8, "ONDO": 7, "UNI": 6, "ARB": 6,
           "TAO": 6, "AAVE": 5, "MNT": 5, "TWT": 4, "PEPE": 4, "APT": 3,
           "LTC": 3, "STRK": 2, "USDT": 15}

CG_IDS = {"ETH": "ethereum", "LINK": "chainlink", "HYPE": "hyperliquid",
          "ONDO": "ondo-finance", "UNI": "uniswap", "ARB": "arbitrum",
          "TAO": "bittensor", "AAVE": "aave", "MNT": "mantle",
          "TWT": "trust-wallet-token", "PEPE": "pepe", "APT": "aptos",
          "LTC": "litecoin", "STRK": "starknet", "BTC": "bitcoin",
          "APE": "apecoin", "USDT": "tether"}

# бюджет и транши: [цена, доля%] — первый транш «по рынку» ценой 0
DEFAULT_LADDERS = {
    "ETH":  {"budget": 3049, "invalidate": 2100,
             "steps": [[0, 25], [2480, 25], [2355, 25], [2180, 25]]},
    "LINK": {"budget": 874, "invalidate": 9.0,
             "steps": [[0, 25], [11.20, 25], [10.60, 25], [9.40, 25]]},
    "HYPE": {"budget": 1624, "invalidate": 65,
             "steps": [[0, 10], [82.7, 30], [77.0, 30], [70.0, 30]]},
    "ONDO": {"budget": 528, "invalidate": 0.30,
             "steps": [[0, 25], [0.385, 25], [0.343, 25], [0.322, 25]]},
    "UNI":  {"budget": 1218, "invalidate": 4.7,
             "steps": [[0, 10], [7.30, 30], [6.00, 30], [5.15, 30]]},
    "ARB":  {"budget": 0, "invalidate": 0.12,
             "steps": [[0, 10], [0.175, 30], [0.155, 30], [0.135, 30]]},
    "TAO":  {"budget": 1218, "invalidate": 185,
             "steps": [[0, 25], [231, 25], [215, 25], [195, 25]]},
    "AAVE": {"budget": 1015, "invalidate": 92,
             "steps": [[0, 25], [124, 25], [116, 25], [100, 25]]},
    "MNT":  {"budget": 1015, "invalidate": 0.45,
             "steps": [[0, 25], [0.57, 25], [0.53, 25], [0.48, 25]]},
    "TWT":  {"budget": 812, "invalidate": 0.40,
             "steps": [[0, 25], [0.52, 25], [0.48, 25], [0.44, 25]]},
    "PEPE": {"budget": 584, "invalidate": 2.55e-6,
             "steps": [[0, 25], [3.65e-6, 25], [3.28e-6, 25], [2.90e-6, 25]]},
    "APT":  {"budget": 609, "invalidate": 0.50,
             "steps": [[0, 25], [0.640, 25], [0.590, 25], [0.520, 25]]},
    "LTC":  {"budget": 609, "invalidate": 43,
             "steps": [[0, 25], [53.7, 25], [50.2, 25], [47.5, 25]]},
    "STRK": {"budget": 406, "invalidate": 0.02,
             "steps": [[0.036, 100]]},
}

HOLD_SNAPSHOT = {"USDT": 15762.246, "ARB": 7533.1829, "ONDO": 2048.706,
                 "LINK": 59.087274, "ETH": 0.2260694, "APE": 3197.8505,
                 "PEPE": 55820110.218}

BTC_PAUSE = 71800


def migrate_73(cfg, state):
    """Разовый переход на портфель из 14 монет."""
    if state.get("migrated_73"):
        return None
    have = {c["symbol"].upper() for c in cfg["coins"]}
    added = []
    for sym, cid in CG_IDS.items():
        if sym in ("USDT",) or sym in have:
            continue
        cfg["coins"].append({"symbol": sym, "coingecko_id": cid, "levels": []})
        added.append(sym)
    for c in cfg["coins"]:
        if c["symbol"].upper() in ("ARB", "ONDO", "PEPE", "APE", "MNT",
                                   "TWT", "APT", "STRK"):
            c["levels"] = []
    cfg["holdings"] = dict(HOLD_SNAPSHOT)
    g = cfg.setdefault("groups", {})
    for sym in TARGETS:
        g[sym] = "cash" if sym == "USDT" else "core"
    g["APE"] = "sell"
    cfg["targets"] = dict(TARGETS)
    cfg["master"] = {"btc_pause": BTC_PAUSE}
    lad = cfg.setdefault("ladders", {})
    for sym, d in DEFAULT_LADDERS.items():
        if sym in lad:
            continue
        total = d["budget"]
        lad[sym] = {"budget": total, "invalidate": d["invalidate"],
                    "steps": [{"price": p, "share": s,
                               "usd": round(total * s / 100), "done": False}
                              for p, s in d["steps"]]}
    cfg.pop("tactical", None)
    save_json(CONFIG_FILE, cfg)
    state["migrated_73"] = True
    save_json(STATE_FILE, state)
    return ("\u2705 Портфель переведён на новый план: 14 монет, лестницы "
            "входа, старые уровни выхода сняты.\nДобавлены: " +
            (", ".join(added) if added else "нет") +
            "\nКнопки внизу обновлены, /plan — план входа")


def fetch_market(cfg, state, max_age=600):
    """Цены и изменения за 24ч/7д/30д одним запросом."""
    c = state.get("mkt_cache") or {}
    if time.time() - float(c.get("ts", 0)) < max_age and c.get("data"):
        return c["data"]
    ids = sorted({c2["coingecko_id"] for c2 in cfg["coins"]} |
                 set(CG_IDS.values()))
    q = urllib.parse.urlencode({
        "vs_currency": "usd", "ids": ",".join(ids), "per_page": 250,
        "price_change_percentage": "24h,7d,30d"})
    try:
        req = urllib.request.Request(CG_MARKETS + "?" + q,
                                     headers={"User-Agent": "cm/7.3"})
        with urllib.request.urlopen(req, timeout=25) as r:
            rows = json.loads(r.read().decode())
    except Exception as e:
        print("[mkt]", e, flush=True)
        return (state.get("mkt_cache") or {}).get("data", {})
    out = {}
    for row in rows:
        out[row["id"]] = {
            "p": row.get("current_price"),
            "c24": row.get("price_change_percentage_24h_in_currency"),
            "c7": row.get("price_change_percentage_7d_in_currency"),
            "c30": row.get("price_change_percentage_30d_in_currency")}
    state["mkt_cache"] = {"ts": time.time(), "data": out}
    return out


def _pct(x):
    if x is None:
        return "—"
    return ("+" if x >= 0 else "") + str(round(float(x), 1)) + "%"


def _price_of(cfg, prices, sym):
    cid = CG_IDS.get(sym.upper())
    if not cid:
        c = find_coin(cfg, sym)
        cid = c["coingecko_id"] if c else None
    return prices.get(cid) if cid else None


def pf_value(cfg, prices):
    total, rows = 0.0, []
    for sym, q in cfg.get("holdings", {}).items():
        p = 1.0 if sym.upper() == "USDT" else _price_of(cfg, prices, sym)
        if not p:
            continue
        v = float(q) * float(p)
        total += v
        rows.append((sym.upper(), float(q), float(p), v))
    rows.sort(key=lambda r: -r[3])
    return total, rows


def maybe_snapshot(cfg, state, prices):
    hist = state.setdefault("pf_hist", [])
    if hist and time.time() - hist[-1][0] < 3600:
        return
    total, _ = pf_value(cfg, prices)
    if total <= 0:
        return
    hist.append([time.time(), round(total, 2)])
    if len(hist) > 900:
        del hist[:len(hist) - 900]


def _delta(state, total, hours):
    hist = state.get("pf_hist") or []
    edge = time.time() - hours * 3600
    old = None
    for ts, v in hist:
        if ts <= edge:
            old = v
        else:
            break
    if not old:
        return None, None
    return total - old, (total - old) / old * 100


def cmd_portfolio73(cfg, state, prices):
    mkt = fetch_market(cfg, state)
    total, rows = pf_value(cfg, prices)
    tg_w = cfg.get("targets_usd", TARGETS_USD)
    out = ["\U0001F4BC ПОРТФЕЛЬ  $" + str(round(total))]
    for label, h in (("24ч", 24), ("7д", 168), ("30д", 720)):
        d, pc = _delta(state, total, h)
        out.append("  " + label + ": " +
                   ("нет данных" if d is None else
                    ("+" if d >= 0 else "") + str(round(d)) + "$ (" +
                    _pct(pc) + ")"))
    out.append("")
    best = worst = None
    for sym, q, p, v in rows:
        cid = CG_IDS.get(sym)
        m = mkt.get(cid, {}) if cid else {}
        c24 = m.get("c24")
        share = v / total * 100 if total else 0
        tgt = cfg.get("targets_usd", TARGETS_USD).get(sym)
        mark = ""
        if tgt is not None:
            mark = " | цель $" + str(tgt) + " (" + str(round(v / tgt * 100)) + "%)"
        out.append(sym + " " + fmt(q) + " × $" + fmt(p) + " = $" +
                   str(round(v)) + " " + _pct(c24) + mark)
        if c24 is not None:
            if best is None or c24 > best[1]:
                best = (sym, c24)
            if worst is None or c24 < worst[1]:
                worst = (sym, c24)
    if best and worst:
        out.append("")
        out.append("Лучшая за сутки: " + best[0] + " " + _pct(best[1]) +
                   " | худшая: " + worst[0] + " " + _pct(worst[1]))
    need = [s for s in tg_w if s not in {r[0] for r in rows} and s != "USDT"]
    if need:
        out.append("Ещё не куплены: " + ", ".join(sorted(need)))
    return "\n".join(out)


def _ladder_lines(cfg, sym, price):
    lad = cfg.get("ladders", {}).get(sym.upper())
    if not lad:
        return []
    lines = []
    for i, s in enumerate(lad["steps"]):
        tag = "Т" + str(i) if i else "рынок"
        if i:
            tag = "Т" + str(i)
        mark = "\u2705" if s.get("done") else "\u25AB\uFE0F"
        if s["price"] == 0:
            lines.append(mark + " по рынку — $" + str(s["usd"]))
        else:
            dist = ""
            if price:
                dist = " (" + _pct((s["price"] - price) / price * 100) + ")"
            lines.append(mark + " " + tag + " $" + fmt(s["price"]) + " — $" +
                         str(s["usd"]) + dist)
    return lines


def cmd_plan(cfg, state, prices):
    btc = prices.get("bitcoin")
    pause = btc and btc < cfg.get("master", {}).get("btc_pause", BTC_PAUSE)
    out = ["\U0001F4CB ПЛАН ВХОДА"]
    out.append("BTC $" + (fmt(btc) if btc else "?") + " — " +
               ("\U0001F534 ПАУЗА, ниже " +
                str(cfg.get("master", {}).get("btc_pause", BTC_PAUSE))
                if pause else "\U0001F7E2 режим рабочий"))
    out.append("")
    for sym in sorted(cfg.get("ladders", {})):
        lad = cfg["ladders"][sym]
        p = _price_of(cfg, prices, sym)
        steps = lad["steps"]
        done = sum(1 for s in steps if s.get("done"))
        nxt = next((s for s in steps if not s.get("done")), None)
        line = sym + " $" + (fmt(p) if p else "?") + " — " + str(done) + "/" + \
            str(len(steps))
        if nxt:
            if nxt["price"] == 0:
                line += " | ближайший: по рынку $" + str(nxt["usd"])
            elif p:
                line += " | ближайший $" + fmt(nxt["price"]) + " (" + \
                    _pct((nxt["price"] - p) / p * 100) + ") $" + str(nxt["usd"])
        else:
            line += " | набран"
        if lad.get("paused"):
            line += " [пауза]"
        out.append(line)
    out.append("")
    out.append("Карточка монеты: /card SYM. Уровни: /levels")
    return "\n".join(out)


def cmd_levels(cfg, state):
    out = ["\U0001F4C8 УРОВНИ (пересчёт по субботам)"]
    last = state.get("levels_recalc")
    out.append("Последний пересчёт: " + (last or "ещё не было") +
               " | авто: ночь вс→пн + движение " +
               str(cfg.get("drift_pct", 20)) + "% по монете\n")
    for sym in sorted(cfg.get("ladders", {})):
        lad = cfg["ladders"][sym]
        ps = [fmt(s["price"]) if s["price"] else "рынок" for s in lad["steps"]]
        out.append(sym + ": " + " / ".join(ps) + "  | слом " +
                   fmt(lad.get("invalidate", 0)))
    prop = state.get("levels_proposal")
    if prop:
        out.append("\n\u26A0\uFE0F Есть предложение пересчёта: /levels apply "
                   "— применить, /levels drop — отклонить")
    return "\n".join(out)


def cmd_card(cfg, state, prices, sym):
    sym = sym.upper()
    mkt = fetch_market(cfg, state)
    cid = CG_IDS.get(sym)
    m = mkt.get(cid, {}) if cid else {}
    p = _price_of(cfg, prices, sym) or m.get("p")
    total, rows = pf_value(cfg, prices)
    q = float(cfg.get("holdings", {}).get(sym, 0) or 0)
    v = q * (p or 0)
    tgt = cfg.get("targets_usd", TARGETS_USD).get(sym)
    out = ["\U0001FA99 " + sym + "  $" + (fmt(p) if p else "?")]
    out.append("24ч " + _pct(m.get("c24")) + " | 7д " + _pct(m.get("c7")) +
               " | 30д " + _pct(m.get("c30")))
    if q:
        share = v / total * 100 if total else 0
        out.append("Позиция: " + fmt(q) + " = $" + str(round(v)) + " (" +
                   str(round(share, 1)) + "% портфеля" +
                   (", цель $" + str(tgt) if tgt else "") + ")")
    else:
        out.append("Позиция: нет" + (", цель $" + str(tgt) if tgt else ""))
    lines = _ladder_lines(cfg, sym, p)
    if lines:
        out.append("\nЛестница:")
        out += lines
        lad = cfg["ladders"][sym]
        out.append("Слом: $" + fmt(lad.get("invalidate", 0)) +
                   (" \u26A0\uFE0F пробит" if p and lad.get("invalidate") and
                    p < lad["invalidate"] else ""))
    cl = corridor_line(sym, state.get("market", {}).get("regimes", {}).get(sym))
    if cl:
        out.append(cl)
    news = [x for x in _recent(state, 168) if sym in x.get("text", "").upper()]
    if news:
        out.append("\nВ каналах за неделю: " + str(len(news)) +
                   " упоминаний, разбор: /news " + sym)
    else:
        out.append("\nВ каналах за неделю не упоминалась")
    return "\n".join(out)


def check_ladders(cfg, prices, state, now):
    alerts = []
    lad_all = cfg.get("ladders", {})
    if not lad_all:
        return alerts
    btc = prices.get("bitcoin")
    limit = cfg.get("master", {}).get("btc_pause", BTC_PAUSE)
    if btc and btc < limit:
        if state.get("btc_pause_day") != now[:10]:
            state["btc_pause_day"] = now[:10]
            alerts.append("\U0001F534 BTC $" + fmt(btc) + " ниже " +
                          str(limit) + " — режим паузы, докупки "
                          "приостановлены до возврата выше уровня")
        return alerts
    fired = state.setdefault("ladder_fired", {})
    for sym, lad in lad_all.items():
        if lad.get("paused"):
            continue
        p = _price_of(cfg, prices, sym)
        if not p:
            continue
        inv = lad.get("invalidate")
        if inv and p < float(inv):
            if state.get("inv_" + sym) != now[:10]:
                state["inv_" + sym] = now[:10]
                lad["auto_paused"] = True
                alerts.append("\u26A0\uFE0F " + sym + " $" + fmt(p) +
                              " ниже уровня слома $" + fmt(inv) +
                              " — это не скидка, лестница на паузу. "
                              "Вернуть: /lresume " + sym)
                lad["paused"] = True
                save_json(CONFIG_FILE, cfg)
            continue
        hit = [i for i, s in enumerate(lad["steps"])
               if not s.get("done") and s["price"] and p <= float(s["price"])]
        if not hit:
            continue
        key = sym + ":" + str(max(hit))
        if time.time() - float(fired.get(key, 0)) < 6 * 3600:
            continue
        fired[key] = time.time()
        usd = sum(lad["steps"][i]["usd"] for i in hit)
        lvl = ", ".join("Т" + str(i) + " $" + fmt(lad["steps"][i]["price"])
                        for i in hit)
        alerts.append("\U0001F535 " + sym + " $" + fmt(p) + " — сработало: " +
                      lvl + "\nПокупка на $" + str(usd) + " ≈ " +
                      fmt(round(usd / p, 6)) + " " + sym +
                      "\nПосле покупки: /bought " + sym + " " + str(max(hit)))
    return alerts


def cmd_bought(cfg, state, prices, sym, idx):
    sym = sym.upper()
    lad = cfg.get("ladders", {}).get(sym)
    if not lad:
        return "Нет лестницы по " + sym
    try:
        i = int(idx)
        lad["steps"][i]["done"] = True
    except Exception:
        return "Формат: /bought SYM НОМЕР_ТРАНША (0 — по рынку)"
    save_json(CONFIG_FILE, cfg)
    left = sum(1 for s in lad["steps"] if not s.get("done"))
    p = _price_of(cfg, prices, sym)
    usd = lad["steps"][i].get("usd", 0)
    extra = ""
    if p and usd:
        qty = usd / p
        h = cfg.setdefault("holdings", {})
        h[sym] = round(float(h.get(sym, 0) or 0) + qty, 8)
        h["USDT"] = round(float(h.get("USDT", 0) or 0) - usd, 2)
        save_json(CONFIG_FILE, cfg)
        extra = "\nОстаток: +" + fmt(qty) + " " + sym + ", USDT -" + str(usd) + \
                " (если сумма иная — /qty " + sym + " N)"
    tr = state.setdefault("trail", {})
    if p and sym not in tr:
        extra += "\n" + cmd_trail(state, cfg, sym, None, p)
    return ("Транш " + str(i) + " по " + sym + " отмечен. Осталось траншей: " +
            str(left) + extra)


def cmd_lpause(cfg, sym, on):
    lad = cfg.get("ladders", {}).get(sym.upper())
    if not lad:
        return "Нет лестницы по " + sym.upper()
    lad["paused"] = on
    lad["auto_paused"] = False
    save_json(CONFIG_FILE, cfg)
    return sym.upper() + (": лестница на паузе" if on else ": лестница снова активна")


def _hist_prices(coin_id, days=90):
    url = ("https://api.coingecko.com/api/v3/coins/" + coin_id +
           "/market_chart?vs_currency=usd&days=" + str(days) + "&interval=daily")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "cm/7.3"})
        with urllib.request.urlopen(req, timeout=25) as r:
            d = json.loads(r.read().decode())
        return [x[1] for x in d.get("prices", [])]
    except Exception as e:
        print("[hist]", coin_id, e, flush=True)
        return []


def build_levels_proposal(cfg, prices, only=None):
    """Т1 — минимум недели, Т2 — минимум месяца (не выше -1/-2.5 ATR от цены)."""
    prop = {}
    regs = state_regimes()
    for sym, lad in cfg.get("ladders", {}).items():
        if only and sym != only:
            continue
        if len(lad["steps"]) < 3:
            continue
        p = _price_of(cfg, prices, sym)
        det = regs.get(sym, {}).get("det", {})
        if not p or not det:
            continue
        t1, t2, inv = _ladder_levels(sym, p, det)
        prop[sym] = {"t": [t1, t2], "inv": inv,
                     "old": [s["price"] for s in lad["steps"][1:3]]}
    return prop


def state_regimes():
    try:
        return load_json(STATE_FILE, {}).get("market", {}).get("regimes", {})
    except Exception:
        return {}


def _set_ref(cfg, prices, syms=None):
    """Запоминаем цену, от которой считались уровни (для правила 20%)."""
    for sym, lad in cfg.get("ladders", {}).items():
        if syms and sym not in syms:
            continue
        p = _price_of(cfg, prices, sym)
        if p:
            lad["ref_price"] = _sig(p, 6)
            lad["ref_day"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")


def check_level_drift(cfg, state, prices):
    """Монета ушла на 20%+ от цены последнего пересчёта — предложить новые уровни."""
    thr = float(cfg.get("drift_pct", 20)) / 100.0
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    fired = state.setdefault("drift_day", {})
    alerts = []
    for sym, lad in cfg.get("ladders", {}).items():
        ref = lad.get("ref_price")
        p = _price_of(cfg, prices, sym)
        if not ref or not p or fired.get(sym) == today:
            continue
        chg = p / float(ref) - 1
        if abs(chg) < thr:
            continue
        one = build_levels_proposal(cfg, prices, only=sym)
        if not one:
            continue
        fired[sym] = today
        state["levels_proposal"] = dict(state.get("levels_proposal") or {}, **one)
        d = one[sym]
        alerts.append("\U0001F4C8 <b>" + sym + "</b> ушёл на " + _pct(chg * 100) +
                      " от цены последнего пересчёта ($" + fmt(ref) + " → $" + fmt(p) +
                      ")\nУровни устарели, предлагаю пересчитать только по " + sym + ":\n" +
                      "Т1/Т2: " + " / ".join(fmt(x) for x in d["old"]) + "  →  " +
                      " / ".join(fmt(x) for x in d["t"]) +
                      "\nСлом: " + fmt(lad.get("invalidate", 0)) + " → " + fmt(d["inv"]) +
                      ("\n\u26A0\uFE0F Рост: новые уровни выше старых. Применяй, только если "
                       "считаешь, что монета закрепилась на новом уровне, а не выстрелила разово."
                       if chg > 0 else "") +
                      "\nПрименить: /levels apply | отклонить: /levels drop")
        save_json(STATE_FILE, state)
    return alerts


def maybe_levels_recalc(cfg, state, prices):
    """Пересчёт по закрытию недели: ночь с воскресенья на понедельник UTC."""
    now = datetime.now(timezone.utc)
    if now.weekday() != 0 or now.hour < 1:      # понедельник, после закрытия вс
        return None
    week = now.strftime("%G-W%V")
    if state.get("levels_week") == week:
        return None
    state["levels_week"] = week
    prop = build_levels_proposal(cfg, prices)
    if not prop:
        return None
    state["levels_proposal"] = dict(state.get("levels_proposal") or {}, **prop)
    save_json(STATE_FILE, state)
    lines = ["\U0001F4C8 Недельный пересчёт уровней (по закрытию воскресенья) — предложение"]
    for sym in sorted(prop):
        d = prop[sym]
        lines.append(sym + ": " +
                     " / ".join(fmt(x) for x in d["old"]) + "  →  " +
                     " / ".join(fmt(x) for x in d["t"]))
    lines.append("\nПрименить: /levels apply | отклонить: /levels drop")
    return "\n".join(lines)


def cmd_levels_apply(cfg, state, yes=True):
    prop = state.get("levels_proposal")
    if not prop:
        return "Нет предложения пересчёта"
    if not yes:
        state.pop("levels_proposal", None)
        save_json(STATE_FILE, state)
        return "Предложение отклонено, уровни прежние"
    n = 0
    for sym, d in prop.items():
        lad = cfg.get("ladders", {}).get(sym)
        if not lad or len(lad["steps"]) < 3:
            continue
        for i, price in zip((1, 2), d["t"]):
            if not lad["steps"][i].get("done"):
                lad["steps"][i]["price"] = price
        lad["invalidate"] = d["inv"]
        if lad.get("auto_paused"):      # ручную паузу (/lpause) не трогаем
            lad["paused"] = False
            lad["auto_paused"] = False
        n += 1
    _set_ref(cfg, _last_prices or {}, set(prop.keys()))
    save_json(CONFIG_FILE, cfg)
    state["levels_recalc"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    state.pop("levels_proposal", None)
    save_json(STATE_FILE, state)
    return "Уровни обновлены по " + str(n) + " монетам. Проверить: /levels"


COINS_INLINE = ["ETH", "LINK", "HYPE", "ONDO", "UNI", "ARB", "TAO", "AAVE",
                "MNT", "TWT", "PEPE", "APT", "LTC", "STRK"]


def coins_markup():
    rows, row = [], []
    for s in COINS_INLINE:
        row.append({"text": s, "callback_data": "card:" + s})
        if len(row) == 4:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return json.dumps({"inline_keyboard": rows}, ensure_ascii=False)


# ======================================================================
#  v7.4: ФАЗЫ, ATR-ТРЕЙЛИНГ, ПОЗИЦИОНИРОВАНИЕ (фандинг/OI/L-S), TOTAL3,
#        СЛОЙ 0, СВИНГ-МОДУЛЬ (бумажный режим), СОБЫТИЯ, ДОЛЛАРОВЫЕ ЦЕЛИ
# ======================================================================

_last_prices = {}
CDC_CANDLES = "https://api.crypto.com/exchange/v1/public/get-candlestick"
HL_INFO = "https://api.hyperliquid.xyz/info"
HL_NAMES = {"PEPE": "kPEPE"}  # на Hyperliquid PEPE торгуется как kPEPE (x1000)
OKX_LS = "https://www.okx.com/api/v5/rubik/stat/contracts/long-short-account-ratio"
BYBIT_LS = "https://api.bybit.com/v5/market/account-ratio"
CG_GLOBAL = "https://api.coingecko.com/api/v3/global"
CG_CHART = "https://api.coingecko.com/api/v3/coins/{id}/market_chart?vs_currency=usd&days={d}&interval=daily"
NO_CDC = {"MNT", "TWT"}  # на Crypto.com не торгуются — свечи из CoinGecko

TARGETS_USD = {"ETH": 3000, "LINK": 2000, "AAVE": 2000, "HYPE": 1000,
               "ONDO": 1000, "UNI": 1000, "ARB": 1000, "TAO": 1000,
               "MNT": 1000, "TWT": 1000, "PEPE": 1000, "APT": 1000,
               "LTC": 1000, "STRK": 300}
SWING_COINS = ["ETH", "LINK", "HYPE", "ONDO", "UNI", "ARB", "TAO", "AAVE",
               "MNT", "TWT", "PEPE", "APT", "LTC", "STRK"]

# калибровка из бэктеста 22.09.2026 (15 монет, 450 дн.): доля верных
# продаж через 5 дн. по режиму BTC и числу условий k (k>=)
CALIB_SELL = {
    "range":      {2: 69, 3: 61, 4: 57, 5: 57},
    "trend_up":   {2: 75, 3: 72, 4: 89, 5: 89},
    "trend_down": {2: 88, 3: 75, 4: 95, 5: 95},
    "parabola":   {2: 43, 3: 42, 4: 30, 5: 30},
    "squeeze":    {2: 69, 3: 61, 4: 57, 5: 57},
    "distribution": {2: 75, 3: 72, 4: 89, 5: 89},
    "unknown":    {2: 67, 3: 61, 4: 56, 5: 56},
}
SPOT_BONUS = 10   # рост одной монеты на мёртвом рынке: +10 п.п. (бэктест 80-100%)
WAVE_PENALTY = 8  # общая волна при k>=4: -8 п.п.


def _get(url, timeout=20, ua="cm/7.4"):
    req = urllib.request.Request(url, headers={"User-Agent": ua})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def fetch_daily(sym, days=90):
    """Дневные свечи [{o,h,l,c,v,t}] от старых к новым.
    Crypto.com (с объёмом); для MNT/TWT — CoinGecko market_chart (псевдосвечи)."""
    if sym not in NO_CDC:
        q = urllib.parse.urlencode({"instrument_name": sym + "_USD",
                                    "timeframe": "1D", "count": days})
        try:
            d = _get(CDC_CANDLES + "?" + q)
            rows = d.get("result", {}).get("data", [])
            out = [{"o": float(x["o"]), "h": float(x["h"]), "l": float(x["l"]),
                    "c": float(x["c"]), "v": float(x.get("v", 0) or 0),
                    "t": int(x["t"])} for x in rows]
            out.sort(key=lambda z: z["t"])
            if len(out) >= 20:
                return out
        except Exception as e:
            print("[daily] cdc", sym, e, flush=True)
    cid = CG_IDS.get(sym)
    if not cid:
        return []
    try:
        d = _get(CG_CHART.format(id=cid, d=days), timeout=25)
        ps = d.get("prices", [])
        vs = {int(x[0] // 86400000): x[1] for x in d.get("total_volumes", [])}
        out, prev = [], None
        for t, c in ps:
            o = prev if prev is not None else c
            out.append({"o": o, "h": max(o, c), "l": min(o, c), "c": c,
                        "v": vs.get(int(t // 86400000), 0), "t": int(t)})
            prev = c
        return out[-days:] if len(out) >= 20 else []
    except Exception as e:
        print("[daily] cg", sym, e, flush=True)
        return []


def calc_atr(candles, period=14):
    if len(candles) < period + 1:
        return None
    trs = []
    for i in range(1, len(candles)):
        h, l, pc = candles[i]["h"], candles[i]["l"], candles[i - 1]["c"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    atr = sum(trs[:period]) / period
    for tr in trs[period:]:
        atr = (atr * (period - 1) + tr) / period
    return atr


def calc_rsi_c(closes, period=14):
    return calc_rsi(closes, period)


def classify_regime(candles):
    """Фаза по последним 20 дням: range / trend_up / trend_down /
    squeeze / parabola / distribution. Возвращает (фаза, детали)."""
    if len(candles) < 30:
        return "unknown", {}
    last = candles[-1]
    w20 = candles[-20:]
    w10 = candles[-10:]
    closes = [x["c"] for x in candles]
    vols = [x["v"] for x in candles]
    hi20, lo20 = max(x["h"] for x in w20), min(x["l"] for x in w20)
    mid = (hi20 + lo20) / 2
    rng_pct = (hi20 - lo20) / mid * 100 if mid else 0
    atr = calc_atr(candles) or 0
    atr_pct = atr / last["c"] * 100 if last["c"] else 0
    atrs = [calc_atr(candles[i - 15:i + 1]) or 0 for i in range(15, len(candles))]
    atr_ref = sorted(atrs)[len(atrs) // 2] if atrs else atr
    vol_avg20 = sum(vols[-21:-1]) / 20 if len(vols) > 21 else (sum(vols) / max(len(vols), 1))
    vol_ratio = last["v"] / vol_avg20 if vol_avg20 else 1.0
    sma20 = sum(closes[-20:]) / 20
    sma50 = sum(closes[-50:]) / 50 if len(closes) >= 50 else sma20
    dist_sma = (last["c"] / sma20 - 1) * 100
    ups = 0
    for x in reversed(w10):
        if x["c"] > x["o"]:
            ups += 1
        else:
            break
    lows5 = [x["l"] for x in candles[-5:]]
    highs5 = [x["h"] for x in candles[-5:]]
    hl_up = all(lows5[i] > lows5[i - 1] for i in range(1, 5))
    hh_dn = all(highs5[i] < highs5[i - 1] for i in range(1, 5))
    body = abs(last["c"] - last["o"])
    span = last["h"] - last["l"]
    # динамика для свинга
    ret1 = (closes[-1] / closes[-2] - 1) * 100 if len(closes) > 1 else 0
    ret1p = (closes[-2] / closes[-3] - 1) * 100 if len(closes) > 2 else 0
    ret7 = (closes[-1] / closes[-8] - 1) * 100 if len(closes) > 8 else 0
    ret30 = (closes[-1] / closes[-31] - 1) * 100 if len(closes) > 31 else 0
    vol3 = (sum(vols[-3:]) / 3) / vol_avg20 if vol_avg20 and len(vols) > 3 else 1.0
    det = {"atr": atr, "atr_pct": round(atr_pct, 2), "hi20": hi20, "lo20": lo20,
           "range_pct": round(rng_pct, 1), "vol_ratio": round(vol_ratio, 2),
           "vol3_ratio": round(vol3, 2), "dist_sma20": round(dist_sma, 1),
           "green_streak": ups, "sma20": sma20, "sma50": sma50,
           "ret1": round(ret1, 2), "ret1_prev": round(ret1p, 2),
           "ret7": round(ret7, 2), "ret30": round(ret30, 2),
           "lo7": min(closes[-7:]), "lo30": min(closes[-30:]),
           "lo90": min(closes), "rsi_d": calc_rsi(closes),
           "prev_close": closes[-2] if len(closes) > 1 else closes[-1],
           "c7ago": closes[-8] if len(closes) > 8 else closes[0]}
    if span and body / span < 0.25 and vol_ratio >= 1.8 and dist_sma > 8:
        return "distribution", det
    if dist_sma > 20 and ups >= 5:
        return "parabola", det
    if atr_ref and atr < atr_ref * 0.6 and rng_pct < 12:
        return "squeeze", det
    if hl_up and last["c"] > sma20:
        return "trend_up", det
    if hh_dn and last["c"] < sma20:
        return "trend_down", det
    if rng_pct < 15:
        return "range", det
    return ("trend_up" if last["c"] > sma20 else "trend_down"), det


REGIME_RU = {"range": "боковик", "trend_up": "тренд вверх",
             "trend_down": "тренд вниз", "squeeze": "сжатие",
             "parabola": "парабола", "distribution": "распределение",
             "unknown": "нет данных"}

REGIME_ACTION = {
    "range": "покупать у нижней границы лестницей, продавать перегрев по свингу",
    "trend_up": "держать, трейлинг вместо целей, докупать на откатах к SMA20",
    "trend_down": "не ловить нож; докупка только по капитуляции (ret7 < -2.5 ATR)",
    "squeeze": "ничего не делать, готовиться — за сжатием следует сильное движение",
    "parabola": "ужать трейлинг вдвое; свинг-продажи по правилам НЕ работают (бэктест 43%)",
    "distribution": "сигнал вершины: не покупать, готовить выход",
}


def cdc_symbols(cfg):
    syms = set(c["symbol"] for c in cfg["coins"])
    syms |= set(cfg.get("holdings", {}).keys())
    return sorted(s for s in syms if s not in ("USDT", "USDC", "GRAM", "ENA",
                                                 "TRX", "BNB", "SOL"))


def daily_recompute(cfg, state, force=False):
    """Раз в сутки: свечи → ATR, фаза, зазоры трейлинга, TOTAL3. state['market']."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    mk = state.setdefault("market", {})
    if mk.get("day") == today and not force:
        return []
    alerts = []
    regs = mk.setdefault("regimes", {})
    log = state.setdefault("regime_log", [])
    for sym in cdc_symbols(cfg):
        cs = fetch_daily(sym)
        if not cs:
            continue
        regime, det = classify_regime(cs)
        prev = regs.get(sym, {}).get("regime")
        corr = None
        try:
            corr = detect_corridor(cs[:-1])      # только закрытые свечи
        except Exception as e:
            print("[corr]", sym, e, flush=True)
        regs[sym] = {"regime": regime, "det": det, "close": cs[-1]["c"],
                     "day": today, "corr": corr}
        ca = corridor_alert(sym, corr, float(cfg.get("holdings", {}).get(sym, 0) or 0) > 0)
        if ca:
            alerts.append(ca)
        log.append({"day": today, "sym": sym, "regime": regime,
                    "price": cs[-1]["c"], "atr": det.get("atr")})
        if prev and prev != regime and has_position(cfg, sym) and \
                float(cfg.get("holdings", {}).get(sym, 0) or 0) > 0:
            alerts.append("\U0001F50E <b>" + sym + "</b>: фаза сменилась " +
                          REGIME_RU.get(prev, prev) + " → <b>" +
                          REGIME_RU.get(regime, regime) + "</b>\n" +
                          "ATR " + str(det.get("atr_pct", 0)) + "%/д, объём x" +
                          str(det.get("vol_ratio")) + ", от SMA20 " +
                          str(det.get("dist_sma20")) + "%\n\U0001F449 " +
                          REGIME_ACTION.get(regime, ""))
        tr = state.get("trail", {}).get(sym)
        if tr and tr.get("auto") and det.get("atr") and cs[-1]["c"]:
            new_pct = round(2.5 * det["atr"] / cs[-1]["c"] * 100, 1)
            new_pct = max(trail_floor(sym), min(new_pct, 35.0))
            if abs(new_pct - tr["pct"]) >= 1.0:
                tr["pct"] = new_pct
        time.sleep(0.3)
    state["regime_log"] = log[-900:]
    mk["day"] = today
    try:
        total3_update(state)
    except Exception as e:
        print("[total3]", e, flush=True)
    save_json(STATE_FILE, state)
    return alerts


def cmd_regime(cfg, state, prices):
    regs = state.get("market", {}).get("regimes", {})
    if not regs:
        return "Фазы ещё не посчитаны — считаю на закрытии дня. /regime now — прямо сейчас"
    out = ["<b>Фазы рынка</b> (" + state["market"].get("day", "?") + ")"]
    for sym in sorted(regs):
        r = regs[sym]
        d = r["det"]
        out.append(sym + ": <b>" + REGIME_RU.get(r["regime"], r["regime"]) +
                   "</b> | ATR " + str(d.get("atr_pct")) + "%/д | 7д " +
                   _pct(d.get("ret7")) + " | от SMA20 " + _pct(d.get("dist_sma20")) +
                   " | объём x" + str(d.get("vol_ratio")) +
                   ((" | " + corridor_line(sym, r)) if corridor_line(sym, r) else ""))
    return "\n".join(out)


def score_regimes(state, horizons=(2, 5, 10)):
    log = state.get("regime_log", [])
    by = {}
    for e in log:
        by.setdefault(e["sym"], {})[e["day"]] = e
    exp_fn = {"trend_up": lambda c: c > 0, "trend_down": lambda c: c < 0,
              "parabola": lambda c: c < 0, "distribution": lambda c: c < 0,
              "range": lambda c: abs(c) < 5, "squeeze": lambda c: abs(c) > 5}
    tot, hit = {}, {}
    for e in log:
        f = exp_fn.get(e["regime"])
        if not f or not e.get("price"):
            continue
        d0 = datetime.strptime(e["day"], "%Y-%m-%d")
        for h in horizons:
            d1 = (d0 + timedelta(days=h)).strftime("%Y-%m-%d")
            later = by.get(e["sym"], {}).get(d1)
            if not later:
                continue
            chg = (later["price"] / e["price"] - 1) * 100
            k = (h, e["regime"], e["sym"])
            tot[k] = tot.get(k, 0) + 1
            hit[k] = hit.get(k, 0) + (1 if f(chg) else 0)
    if not tot:
        return "Счёт пока пуст — первые результаты через 2 дня после запуска"
    out = ["<b>Счёт фаз</b> (попаданий / проверок)"]
    for h in horizons:
        rows = [k for k in tot if k[0] == h]
        if not rows:
            continue
        out.append("")
        out.append("<b>Горизонт " + str(h) + " дн.</b>")
        agg = {}
        for k in rows:
            a = agg.setdefault(k[1], [0, 0])
            a[0] += hit[k]; a[1] += tot[k]
        for r in sorted(agg):
            hh, tt = agg[r]
            out.append(REGIME_RU.get(r, r) + ": " + str(hh) + "/" + str(tt) +
                       " (" + str(round(hh / tt * 100)) + "%)")
    mid = horizons[len(horizons) // 2]
    per = {}
    for k in tot:
        if k[0] != mid:
            continue
        a = per.setdefault(k[2], [0, 0])
        a[0] += hit[k]; a[1] += tot[k]
    if per:
        out.append("")
        out.append("<b>По монетам (" + str(mid) + " дн.)</b>")
        for s in sorted(per):
            hh, tt = per[s]
            out.append(s + ": " + str(hh) + "/" + str(tt) + " (" +
                       str(round(hh / tt * 100)) + "%)")
    return "\n".join(out)


# ---------------- позиционирование: Hyperliquid + L/S ----------------

def hl_snapshot():
    """{COIN: {funding: %/8ч, oi_usd, mark}}. HL отдаёт ставку ЗА ЧАС → ×8."""
    body = json.dumps({"type": "metaAndAssetCtxs"}).encode()
    req = urllib.request.Request(HL_INFO, data=body, headers={
        "content-type": "application/json", "User-Agent": "cm/7.4"})
    with urllib.request.urlopen(req, timeout=20) as r:
        meta, ctxs = json.loads(r.read().decode())
    out = {}
    for u, c in zip(meta.get("universe", []), ctxs):
        try:
            mark = float(c.get("markPx") or 0)
            oi = float(c.get("openInterest") or 0) * mark
            f = float(c.get("funding") or 0) * 100 * 8  # час → 8ч, доля → %
            out[u["name"]] = {"funding": round(f, 4), "oi_usd": oi, "mark": mark}
        except Exception:
            continue
    return out


def fetch_ls(sym):
    """Доля счетов в лонге, %. OKX → Bybit → None."""
    try:
        d = _get(OKX_LS + "?ccy=" + sym + "&period=1H", timeout=8)
        rows = d.get("data") or []
        if rows:
            r = float(rows[0][1])          # long/short ratio
            return round(r / (1 + r) * 100, 1)
    except Exception as e:
        print("[ls] okx", sym, type(e).__name__, flush=True)
    try:
        d = _get(BYBIT_LS + "?category=linear&symbol=" + sym +
                 "USDT&period=1h&limit=1", timeout=8)
        rows = (d.get("result") or {}).get("list") or []
        if rows:
            return round(float(rows[0]["buyRatio"]) * 100, 1)
    except Exception as e:
        print("[ls] bybit", sym, type(e).__name__, flush=True)
    return None


def positioning_check(cfg, state):
    """Раз в час: фандинг, OI, L/S по нашим монетам; алерты при перегреве."""
    st = state.setdefault("pos", {})
    if time.time() - st.get("t", 0) < 3600:
        return []
    try:
        snap = hl_snapshot()
    except Exception as e:
        print("[hl]", e, flush=True)
        snap = {}
    st["t"] = time.time()
    hist = st.setdefault("hist", {})
    alerts = []
    thr_f = cfg.get("funding_alert_pct", 0.05)
    ls_on = st.get("ls_ok", True)
    ls_fail = ls_good = 0
    for sym in cdc_symbols(cfg):
        d = snap.get(HL_NAMES.get(sym, sym))
        ls = fetch_ls(sym) if ls_on else None
        if ls_on:
            if ls is None:
                ls_fail += 1
            else:
                ls_good += 1
            if ls_fail >= 3 and not ls_good:
                ls_on = False   # оба источника молчат — не держать цикл
        if not d and ls is None:
            continue
        h = hist.setdefault(sym, [])
        h.append({"t": st["t"], "oi": d["oi_usd"] if d else None,
                  "f": d["funding"] if d else None, "ls": ls})
        hist[sym] = h[-48:]
        if not d:
            continue
        oi_prev = next((x["oi"] for x in h[:-11] if x.get("oi")), None) \
            if len(h) >= 12 else None
        oi_chg = ((d["oi_usd"] / oi_prev - 1) * 100) if oi_prev else 0
        held = float(cfg.get("holdings", {}).get(sym, 0) or 0) > 0
        if held and (abs(d["funding"]) >= thr_f or abs(oi_chg) >= 25):
            key = sym + ":" + datetime.now(timezone.utc).strftime("%Y-%m-%d")
            if st.setdefault("fired", {}).get(key):
                continue
            st["fired"][key] = True
            side = "лонги переполнены" if d["funding"] > 0 else "шорты переполнены"
            alerts.append("\U0001F4CA <b>" + sym + "</b> позиционирование\n"
                          "Фандинг " + str(d["funding"]) + "%/8ч (" +
                          str(round(d["funding"] * 3 * 365)) + "% годовых) — " + side +
                          "\nOI $" + str(round(d["oi_usd"] / 1e6, 1)) + "M, за 12ч " +
                          ("%+.0f" % oi_chg) + "%" +
                          ((", в лонге " + str(ls) + "% счетов") if ls else "") +
                          "\n\U0001F449 " +
                          ("риск сквиза вниз — проверить трейлинг" if d["funding"] > 0
                           else "топливо для сквиза вверх"))
        time.sleep(0.2)
    if st.get("ls_ok", True) and ls_fail >= 3 and not ls_good:
        st["ls_ok"] = False   # недоступны с сервера — включить снова: /pos ls on
        print("[ls] отключаю L/S: источники недоступны", flush=True)
    save_json(STATE_FILE, state)
    return alerts


def cmd_pos(cfg, state):
    st = state.get("pos", {})
    hist = st.get("hist", {})
    if not hist:
        return "Данных по позиционированию пока нет (первый снимок — в течение часа)"
    out = ["<b>Позиционирование</b> (Hyperliquid + L/S OKX/Bybit)"]
    for sym in sorted(hist):
        h = [x for x in hist[sym] if x.get("f") is not None]
        cur = hist[sym][-1]
        line = sym + ": "
        if cur.get("f") is not None:
            base = h[0] if h else cur
            chg = ((cur["oi"] / base["oi"] - 1) * 100) if base.get("oi") else 0
            line += ("фандинг " + str(cur["f"]) + "%/8ч, OI $" +
                     str(round(cur["oi"] / 1e6, 1)) + "M (" + ("%+.0f" % chg) +
                     "% за " + str(len(h)) + "ч)")
        else:
            line += "нет на HL"
        if cur.get("ls") is not None:
            line += " | лонг " + str(cur["ls"]) + "%"
        out.append(line)
    if not st.get("ls_ok", True):
        out.append("\nL/S отключён: OKX и Bybit недоступны с сервера. Попробовать снова: /pos ls on")
    return "\n".join(out)


# ---------------- TOTAL3 и слой 0 ----------------

def total3_update(state):
    """Раз в сутки: TOTAL3 без стейблов и доля альтов. Историю копим сами."""
    d = _get(CG_GLOBAL, timeout=20).get("data", {})
    total = float(d.get("total_market_cap", {}).get("usd", 0))
    pc = d.get("market_cap_percentage", {})
    stab = sum(float(pc.get(k, 0)) for k in ("usdt", "usdc", "dai", "usde", "usds"))
    alt = 100 - float(pc.get("btc", 0)) - float(pc.get("eth", 0)) - stab
    t3 = total * alt / 100
    hist = state.setdefault("total3", [])
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if hist and hist[-1][0] == day:
        hist[-1] = [day, round(t3 / 1e9, 2), round(alt, 2), round(float(pc.get("btc", 0)), 2)]
    else:
        hist.append([day, round(t3 / 1e9, 2), round(alt, 2), round(float(pc.get("btc", 0)), 2)])
    del hist[:-400]


def total3_view(state):
    h = state.get("total3") or []
    if not h:
        return None
    cur = h[-1]
    vals = [x[1] for x in h]
    out = {"t3": cur[1], "alt_share": cur[2], "btc_dom": cur[3], "days": len(h)}
    if len(vals) >= 20:
        s20 = sum(vals[-20:]) / 20
        out["vs_sma20"] = round((cur[1] / s20 - 1) * 100, 1)
    if len(vals) >= 50:
        s50 = sum(vals[-50:]) / 50
        out["vs_sma50"] = round((cur[1] / s50 - 1) * 100, 1)
    if len(h) >= 8:
        out["share_7d"] = round(cur[2] - h[-8][2], 2)
        out["t3_7d"] = round((cur[1] / h[-8][1] - 1) * 100, 1)
    return out


def market_mode(cfg, state):
    """Слой 0: фаза BTC, ширина рынка, TOTAL3, ETH/BTC."""
    regs = state.get("market", {}).get("regimes", {})
    btc = regs.get("BTC", {})
    breadth_n, breadth_t = 0, 0
    for s in SWING_COINS:
        r = regs.get(s)
        if not r:
            continue
        breadth_t += 1
        if r["close"] > r["det"].get("sma20", r["close"]):
            breadth_n += 1
    width = "wave" if breadth_n >= 10 else ("spot" if breadth_n <= 5 else "mid")
    if breadth_t < 8:
        width = "unknown"
    mkt = state.get("mkt_cache", {}).get("data", {})
    e7 = (mkt.get("ethereum") or {}).get("c7")
    b7 = (mkt.get("bitcoin") or {}).get("c7")
    ethbtc7 = round(e7 - b7, 1) if e7 is not None and b7 is not None else None
    return {"btc": btc.get("regime", "unknown"), "btc_det": btc.get("det", {}),
            "breadth": breadth_n, "breadth_total": breadth_t, "width": width,
            "total3": total3_view(state), "ethbtc7": ethbtc7}


WIDTH_RU = {"wave": "общая волна", "spot": "точечный рост", "mid": "смешанно",
            "unknown": "нет данных"}


def cmd_market(cfg, state, prices):
    m = market_mode(cfg, state)
    d = m["btc_det"]
    out = ["\U0001F30D <b>РЫНОК</b>"]
    out.append("BTC: <b>" + REGIME_RU.get(m["btc"], m["btc"]) + "</b>" +
               ((" | 7д " + _pct(d.get("ret7")) + " | от SMA20 " +
                 _pct(d.get("dist_sma20")) + " | ATR " + str(d.get("atr_pct")) + "%")
                if d else ""))
    out.append("Ширина: " + str(m["breadth"]) + " из " + str(m["breadth_total"]) +
               " альтов выше SMA20 — " + WIDTH_RU[m["width"]])
    t3 = m["total3"]
    if t3:
        line = "TOTAL3 без стейблов: $" + str(t3["t3"]) + " млрд, доля альтов " + \
               str(t3["alt_share"]) + "%, доминация BTC " + str(t3["btc_dom"]) + "%"
        if "t3_7d" in t3:
            line += "\n  за 7д: TOTAL3 " + _pct(t3["t3_7d"]) + ", доля альтов " + \
                    ("+" if t3["share_7d"] >= 0 else "") + str(t3["share_7d"]) + " п.п."
        if "vs_sma20" in t3:
            line += "\n  к SMA20 " + _pct(t3["vs_sma20"])
            if "vs_sma50" in t3:
                line += ", к SMA50 " + _pct(t3["vs_sma50"])
        else:
            line += "\n  средняя 20д будет через " + str(20 - t3["days"]) + " дн."
        out.append(line)
    if m["ethbtc7"] is not None:
        out.append("ETH против BTC за 7д: " + ("+" if m["ethbtc7"] >= 0 else "") +
                   str(m["ethbtc7"]) + " п.п. — " +
                   ("ротация в альты" if m["ethbtc7"] > 3 else
                    "рынок ведёт BTC" if m["ethbtc7"] < -3 else "нейтрально"))
    ev = upcoming_events(cfg, 7)
    if ev:
        out.append("\nСобытия 7 дней: " + "; ".join(
            e["sym"] + " " + e["date"][5:] + " " + e["what"] for e in ev))
    regs_ = state.get("market", {}).get("regimes", {})
    side = [s for s in SWING_COINS if ((regs_.get(s) or {}).get("corr") or {}).get("active")]
    if side:
        out.append("В боковике: " + ", ".join(side))
    out.append("\nПравило дня: " + REGIME_ACTION.get(m["btc"], "—"))
    return "\n".join(out)


# ---------------- события (разлоки и т.п.) ----------------

def upcoming_events(cfg, days=7, sym=None):
    today = datetime.now(timezone.utc).date()
    out = []
    for e in cfg.get("events", []):
        try:
            d = datetime.strptime(e["date"], "%Y-%m-%d").date()
        except Exception:
            continue
        delta = (d - today).days
        if -1 <= delta <= days and (sym is None or e["sym"] == sym):
            out.append(dict(e, days=delta))
    return sorted(out, key=lambda x: x["days"])


def cmd_events(cfg, arg):
    p = arg.split(None, 3)
    if p and p[0].lower() == "add" and len(p) >= 3:
        try:
            datetime.strptime(p[2], "%Y-%m-%d")
        except ValueError:
            return "Дата в формате ГГГГ-ММ-ДД: /event add ARB 2026-09-23 разлок 139M"
        cfg.setdefault("events", []).append(
            {"sym": p[1].upper(), "date": p[2], "what": p[3] if len(p) > 3 else "событие"})
        save_json(CONFIG_FILE, cfg)
        return "Добавлено: " + p[1].upper() + " " + p[2]
    if p and p[0].lower() == "del" and len(p) >= 3:
        before = len(cfg.get("events", []))
        cfg["events"] = [e for e in cfg.get("events", [])
                         if not (e["sym"] == p[1].upper() and e["date"] == p[2])]
        save_json(CONFIG_FILE, cfg)
        return "Удалено: " + str(before - len(cfg["events"]))
    ev = sorted(cfg.get("events", []), key=lambda e: e["date"])
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    ev = [e for e in ev if e["date"] >= today]
    if not ev:
        return "Событий нет. Добавить: /event add SYM ГГГГ-ММ-ДД описание"
    return "\U0001F4C5 События:\n" + "\n".join(
        e["date"] + " " + e["sym"] + " — " + e["what"] for e in ev) + \
        "\n\nДобавить: /event add SYM ГГГГ-ММ-ДД описание | убрать: /event del SYM ДАТА"


# ---------------- свинг-модуль ----------------

def swing_conditions(cfg, state, sym, prices=None):
    """Возвращает (условия продажи dict, условия откупа dict, данные) или None.
    Дневные величины пересчитываются от живой цены (ret7, dist_sma20)."""
    regs = state.get("market", {}).get("regimes", {})
    r = regs.get(sym)
    b = regs.get("BTC")
    if not r or not b:
        return None
    d, bd = dict(r["det"]), dict(b["det"])
    atr_pct = d.get("atr_pct") or 0
    if not atr_pct:
        return None
    live = _price_of(cfg, prices, sym) if prices else None
    if live and d.get("c7ago") and d.get("sma20"):
        d["ret7"] = round((live / d["c7ago"] - 1) * 100, 2)
        d["dist_sma20"] = round((live / d["sma20"] - 1) * 100, 1)
        r = dict(r, close=live)
    bl = _price_of(cfg, prices, "BTC") if prices else None
    if bl and bd.get("c7ago"):
        bd["ret7"] = round((bl / bd["c7ago"] - 1) * 100, 2)
    tech = state.get("tech", {}).get("data", {}).get(sym, {})
    rsi4 = tech.get("rsi")
    rsi = rsi4 if rsi4 is not None else d.get("rsi_d")
    hi_thr, lo_thr = (75, 45) if rsi4 is not None else (70, 40)
    ph = state.get("pos", {}).get("hist", {}).get(sym, [])
    cur = ph[-1] if ph else {}
    oi_prev = next((x["oi"] for x in ph[:-11] if x.get("oi")), None) if len(ph) >= 12 else None
    oi_chg = ((cur["oi"] / oi_prev - 1) * 100) if oi_prev and cur.get("oi") else 0
    rel7 = d["ret7"] - bd["ret7"]
    sell = {
        "C1 растянутость 7д ≥ 2 ATR": d["ret7"] / atr_pct >= 2.0,
        "C2 RSI" + ("4ч" if rsi4 is not None else "дн") + " ≥ " + str(hi_thr):
            rsi is not None and rsi >= hi_thr,
        "C3 опережает BTC ≥ 20 п.п. за 7д": rel7 >= 20,
        "C4 день выноса вчера (> 2 ATR)": d.get("ret1_prev", 0) > 2 * atr_pct,
        "C5 выше SMA20 на ≥ 2 ATR": d["dist_sma20"] >= 2 * atr_pct,
        "C6 фандинг ≥ 0.05%/8ч или OI +25%": (cur.get("f") or 0) >= 0.05 or oi_chg >= 25,
        "C7 в лонге ≥ 65% счетов": (cur.get("ls") or 0) >= 65,
    }
    buy = {
        "B1 цена ≤ SMA20": r["close"] <= d["sma20"],
        "B2 RSI ≤ " + str(lo_thr): rsi is not None and rsi <= lo_thr,
        "B3 падение 7д ≥ 1.5 ATR": d["ret7"] <= -1.5 * atr_pct,
        "B4 не сильнее BTC за 7д": rel7 <= 0,
    }
    info = {"price": r["close"], "atr_pct": atr_pct, "ret7": d["ret7"],
            "rel7": round(rel7, 1), "rsi": rsi, "dist": d["dist_sma20"],
            "vol3": d.get("vol3_ratio"), "f": cur.get("f"), "ls": cur.get("ls"),
            "oi_chg": round(oi_chg), "regime": r["regime"], "sma20": d["sma20"]}
    return sell, buy, info


def swing_confidence(k_core, k_all, btc_regime, width):
    tbl = CALIB_SELL.get(btc_regime, CALIB_SELL["unknown"])
    k = max(2, min(k_all, 5))
    conf = tbl.get(k, tbl[2])
    if width == "spot" and k_core >= 3:
        conf += SPOT_BONUS
    if width == "wave" and k_all >= 4:
        conf -= WAVE_PENALTY
    return max(5, min(conf, 97))


def swing_check(cfg, state, prices):
    """Раз в час: сигналы перегрева (продать часть) и подсказки откупа."""
    sw = cfg.setdefault("swing", {"mode": "paper", "min_conf": 55, "cooldown_days": 5})
    if sw.get("mode") == "off":
        return []
    st = state.setdefault("swing", {"paper": [], "fired": {}})
    if time.time() - st.get("t", 0) < 3600:
        return []
    st["t"] = time.time()
    m = market_mode(cfg, state)
    btc_reg, width = m["btc"], m["width"]
    paper = sw.get("mode", "paper") == "paper"
    tag = "\U0001F4DD ТЕСТ " if paper else ""
    alerts = []
    cd = float(sw.get("cooldown_days", 5)) * 86400
    now_ts = time.time()
    for sym in SWING_COINS:
        res = swing_conditions(cfg, state, sym, prices)
        if not res:
            continue
        sell, buy, info = res
        held = float(cfg.get("holdings", {}).get(sym, 0) or 0)
        if not paper and held <= 0:
            continue
        p = _price_of(cfg, prices, sym) or info["price"]
        ev = upcoming_events(cfg, 5, sym)
        # ---- продажа части ----
        k_core = sum(1 for k, v in list(sell.items())[:5] if v)
        k_all = sum(1 for v in sell.values() if v)
        thr = 2
        if ev:
            thr = max(1, thr - 1)
        if btc_reg in ("parabola",):
            thr = 99   # по бэктесту не работает — только трейлинг
        key = sym + ":sell"
        if k_all >= thr and now_ts - float(st["fired"].get(key, 0)) >= cd:
            conf = swing_confidence(k_core, k_all, btc_reg, width)
            if ev:
                conf = min(97, conf + 5)
            if conf >= float(sw.get("min_conf", 55)):
                st["fired"][key] = now_ts
                share = 50 if (width == "spot" and k_core >= 3) or k_all >= 4 else 30
                usd = round(held * p * share / 100) if held > 0 else \
                    round(cfg.get("targets_usd", TARGETS_USD).get(sym, 1000) * share / 100)
                ok = [k for k, v in sell.items() if v]
                no = [k for k, v in sell.items() if not v]
                txt = (tag + "\U0001F536 <b>ПЕРЕГРЕВ " + sym + "</b> $" + fmt(p) +
                       " (" + _pct(info["dist"]) + " от SMA20, 7д " + _pct(info["ret7"]) + ")\n" +
                       "Уверенность <b>" + str(conf) + "%</b> — " + str(k_all) + " из 7: " +
                       "; ".join(x.split(" ", 1)[0] for x in ok) + "\n" +
                       "Не сработало: " + ("; ".join(x.split(" ", 1)[0] for x in no) or "—") + "\n" +
                       "Рынок: BTC " + REGIME_RU.get(btc_reg, btc_reg) + ", " + WIDTH_RU[width] +
                       ((", событие: " + ev[0]["what"] + " " + ev[0]["date"][5:]) if ev else "") + "\n" +
                       "\U0001F449 Продать " + str(share) + "% ≈ $" + str(usd) +
                       (" ≈ " + fmt(round(usd / p, 6)) + " " + sym if p else "") + "\n" +
                       "Откуп: у SMA20 $" + fmt(_sig(info["sma20"])) + " или ниже, только по подсказке бота\n" +
                       ("(тест: ничего не делай, бот ведёт счёт сам)" if paper else
                        "После сделки: /sold " + sym + " " + str(share) + " " + fmt(p)))
                st["paper"].append({"t": now_ts, "day": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                                    "sym": sym, "side": "sell", "price": p, "k": k_all,
                                    "k_core": k_core, "conf": conf, "regime": btc_reg,
                                    "width": width, "share": share})
                alerts.append(txt)
        # ---- подсказка откупа (только два рабочих случая) ----
        kb = sum(1 for v in buy.values() if v)
        keyb = sym + ":buy"
        if ev or now_ts - float(st["fired"].get(keyb, 0)) < cd:
            continue
        reason = None
        if width == "wave" and kb >= 3:
            reason, conf = "откат внутри широкого альт-ралли", (60 if kb == 3 else 75)
        elif btc_reg == "trend_down" and info["ret7"] <= -2.5 * info["atr_pct"] and kb >= 3:
            reason, conf = "капитуляция при падающем BTC", 61
        if reason:
            st["fired"][keyb] = now_ts
            st["paper"].append({"t": now_ts, "day": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                                "sym": sym, "side": "buy", "price": p, "k": kb,
                                "conf": conf, "regime": btc_reg, "width": width})
            alerts.append(tag + "\U0001F537 <b>ОТКАТ " + sym + "</b> $" + fmt(p) +
                          " (7д " + _pct(info["ret7"]) + ", RSI " + str(info["rsi"]) + ")\n" +
                          "Уверенность " + str(conf) + "% — " + reason + "\n" +
                          "\U0001F449 Откуп малой частью (25% от проданного или транш лестницы)\n" +
                          ("(тест)" if paper else "После сделки: /bought " + sym + " N"))
    st["paper"] = st["paper"][-400:]
    save_json(STATE_FILE, state)
    return alerts


def cmd_swing(cfg, state, prices, arg=""):
    a = arg.split()
    sw = cfg.setdefault("swing", {"mode": "paper", "min_conf": 55, "cooldown_days": 5})
    if a and a[0].lower() in ("paper", "live", "off"):
        sw["mode"] = a[0].lower()
        save_json(CONFIG_FILE, cfg)
        return "Свинг: режим " + sw["mode"] + (
            " — сигналы только для счёта, сделок не предлагает" if sw["mode"] == "paper"
            else " — сигналы по реальным позициям" if sw["mode"] == "live" else " — выключен")
    if a and a[0].lower() == "conf" and len(a) == 2:
        sw["min_conf"] = float(a[1])
        save_json(CONFIG_FILE, cfg)
        return "Минимальная уверенность для сигнала: " + a[1] + "%"
    m = market_mode(cfg, state)
    out = ["\U0001F504 <b>СВИНГ</b> (режим " + sw.get("mode", "paper") + ", порог " +
           str(sw.get("min_conf", 55)) + "%)",
           "BTC " + REGIME_RU.get(m["btc"], m["btc"]) + ", " + WIDTH_RU[m["width"]] +
           " (" + str(m["breadth"]) + "/" + str(m["breadth_total"]) + ")", ""]
    if a and a[0].upper() in SWING_COINS:
        sym = a[0].upper()
        res = swing_conditions(cfg, state, sym, prices)
        if not res:
            return "Нет данных по " + sym + " (фазы считаются раз в сутки)"
        sell, buy, info = res
        out.append("<b>" + sym + "</b> $" + fmt(info["price"]) + " | ATR " +
                   str(info["atr_pct"]) + "% | 7д " + _pct(info["ret7"]) +
                   " | против BTC " + _pct(info["rel7"]) + " | RSI " + str(info["rsi"]))
        out.append("Фандинг " + str(info["f"]) + "%/8ч | OI 12ч " + _pct(info["oi_chg"]) +
                   " | лонг " + str(info["ls"]) + "% | объём 3д x" + str(info["vol3"]))
        out.append("\nПродажа (" + str(sum(sell.values())) + "/7):")
        out += [("✅ " if v else "⬜ ") + k for k, v in sell.items()]
        out.append("\nОткуп (" + str(sum(buy.values())) + "/4):")
        out += [("✅ " if v else "⬜ ") + k for k, v in buy.items()]
        return "\n".join(out)
    rows = []
    for sym in SWING_COINS:
        res = swing_conditions(cfg, state, sym, prices)
        if not res:
            rows.append(sym + ": нет данных")
            continue
        sell, buy, info = res
        ks, kb = sum(sell.values()), sum(buy.values())
        mark = "\U0001F536" if ks >= 3 else ("\U0001F537" if kb >= 3 else "▫️")
        rows.append(mark + " " + sym + " $" + fmt(info["price"]) + " | продажа " +
                    str(ks) + "/7 | откуп " + str(kb) + "/4 | 7д " + _pct(info["ret7"]))
    out += rows
    out.append("\nПодробно: /swing SYM. Счёт: /sscore. Режим: /swing paper|live|off")
    return "\n".join(out)


def cmd_sscore(state):
    """Счёт свинг-сигналов: через 5 и 10 дней по дневным закрытиям."""
    paper = state.get("swing", {}).get("paper", [])
    if not paper:
        return "Свинг-сигналов ещё не было"
    by = {}
    for e in state.get("regime_log", []):
        by.setdefault(e["sym"], {})[e["day"]] = e["price"]
    out = ["\U0001F3AF <b>Счёт свинга</b>"]
    for side, name in (("sell", "Продажи"), ("buy", "Откупы")):
        for h in (5, 10):
            tot = hit = 0
            move = []
            for s in paper:
                if s["side"] != side:
                    continue
                d1 = (datetime.strptime(s["day"], "%Y-%m-%d") + timedelta(days=h)).strftime("%Y-%m-%d")
                later = by.get(s["sym"], {}).get(d1)
                if not later:
                    continue
                chg = (later / s["price"] - 1) * 100
                tot += 1
                ok = chg < 0 if side == "sell" else chg > 0
                hit += 1 if ok else 0
                move.append(chg)
            if tot:
                med = sorted(move)[len(move) // 2]
                out.append(name + " " + str(h) + " дн.: " + str(hit) + "/" + str(tot) +
                           " (" + str(round(hit / tot * 100)) + "%), медианный ход " +
                           _pct(med))
    pend = [s for s in paper if (time.time() - s["t"]) < 5 * 86400]
    out.append("\nВсего сигналов: " + str(len(paper)) + ", ждут проверки: " + str(len(pend)))
    last = paper[-8:]
    out.append("\nПоследние:")
    for s in reversed(last):
        out.append(s["day"][5:] + " " + ("\U0001F536" if s["side"] == "sell" else "\U0001F537") +
                   " " + s["sym"] + " $" + fmt(s["price"]) + " " + str(s["conf"]) + "%")
    return "\n".join(out)


# ---------------- недельное закрытие ниже слома ----------------

def check_weekly_break(cfg, prices, state):
    """В понедельник утром: недельное закрытие (воскресенье) ниже слома → продать."""
    now = datetime.now(timezone.utc)
    if now.weekday() != 0 or now.hour < 1:
        return []
    week = now.strftime("%G-W%V")
    if state.get("wk_break") == week:
        return []
    state["wk_break"] = week
    by = {}
    for e in state.get("regime_log", []):
        by.setdefault(e["sym"], {})[e["day"]] = e["price"]
    sunday = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    alerts = []
    for sym, lad in cfg.get("ladders", {}).items():
        held = float(cfg.get("holdings", {}).get(sym, 0) or 0)
        inv = lad.get("invalidate")
        if held <= 0 or not inv:
            continue
        reg = state.get("market", {}).get("regimes", {}).get(sym, {})
        close = reg.get("det", {}).get("prev_close") if reg.get("day") == now.strftime("%Y-%m-%d") else None
        if close is None:
            close = by.get(sym, {}).get(sunday) or _price_of(cfg, prices, sym)
        if close and close < float(inv):
            alerts.append("\U0001F534 <b>" + sym + "</b>: неделя закрылась на $" + fmt(close) +
                          " ниже слома $" + fmt(inv) + " (" +
                          _pct((close / float(inv) - 1) * 100) + ")\n" +
                          "\U0001F449 По правилу — продать позицию в понедельник (~$" +
                          str(round(held * close)) + "). Лестница на паузе.\n" +
                          "После сделки: /sold " + sym + " 100 " + fmt(close))
            lad["paused"] = True
    if alerts:
        save_json(CONFIG_FILE, cfg)
    save_json(STATE_FILE, state)
    return alerts


# ---------------- блок для ИИ ----------------

def ai_market_block(cfg, state):
    try:
        m = market_mode(cfg, state)
    except Exception:
        return ""
    lines = ["РЫНОК (слой 0): BTC " + REGIME_RU.get(m["btc"], m["btc"]) +
             ", ширина " + str(m["breadth"]) + "/" + str(m["breadth_total"]) +
             " (" + WIDTH_RU[m["width"]] + ")"]
    t3 = m["total3"]
    if t3:
        lines.append("TOTAL3 без стейблов $" + str(t3["t3"]) + " млрд, доля альтов " +
                     str(t3["alt_share"]) + "%" +
                     ((", к SMA20 " + _pct(t3["vs_sma20"])) if "vs_sma20" in t3 else ""))
    regs = state.get("market", {}).get("regimes", {})
    rl = []
    for s in sorted(regs):
        d = regs[s]["det"]
        rl.append(s + ": " + REGIME_RU.get(regs[s]["regime"], "?") + ", 7д " +
                  _pct(d.get("ret7")) + ", ATR " + str(d.get("atr_pct")) + "%")
    if rl:
        lines.append("ФАЗЫ: " + "; ".join(rl))
    ph = state.get("pos", {}).get("hist", {})
    pl = []
    for s in sorted(ph):
        c = ph[s][-1] if ph[s] else {}
        if c.get("f") is not None:
            pl.append(s + " " + str(c["f"]) + "%/8ч" +
                      ((" лонг " + str(c["ls"]) + "%") if c.get("ls") else ""))
    if pl:
        lines.append("ФАНДИНГ: " + "; ".join(pl))
    cls = [s + " " + corridor_line(s, regs.get(s)) for s in sorted(regs) if corridor_line(s, regs.get(s))]
    if cls:
        lines.append("БОКОВИКИ (информационно; пробой вверх — не сигнал покупки, 40% ложных): " +
                     "; ".join(cls))
    ev = upcoming_events(cfg, 14)
    if ev:
        lines.append("СОБЫТИЯ 14 ДН.: " + "; ".join(
            e["sym"] + " " + e["date"] + " " + e["what"] for e in ev))
    tg = cfg.get("targets_usd", TARGETS_USD)
    lines.append("ЦЕЛИ ПОРТФЕЛЯ ($): " + ", ".join(k + " " + str(v) for k, v in tg.items()))
    tr = state.get("trail", {})
    lines.append("АКТИВНЫЕ ТРЕЙЛИНГИ: " + ("; ".join(
        s + " -" + str(v["pct"]) + "% от $" + fmt(v["max"]) for s, v in tr.items()) or
        "НЕТ НИ ОДНОГО — не выдумывай трейлинги"))
    return "\n".join(lines)


# ---------------- миграция на 7.4 ----------------

def _sig(x, n=4):
    return float(format(float(x), "." + str(n) + "g"))


def _ladder_levels(sym, price, det):
    """Т1 = мин. 7д, Т2 = мин. 30д (не выше -1/-2 ATR от цены); слом."""
    atr = det.get("atr_pct", 8) / 100
    t1 = min(det.get("lo7", price), price * (1 - 1.0 * atr))
    inv = max(det.get("lo90", price * 0.7) * 0.92, price * (1 - 4 * atr))
    inv = min(inv, price * 0.85, t1 * 0.9)
    t2 = min(det.get("lo30", t1), t1 * (1 - 1.5 * atr))
    t2 = max(t2, inv * 1.06)          # Т2 всегда выше слома
    t2 = min(t2, t1 * 0.96)           # и ниже Т1
    if t2 < inv * 1.03:
        inv = t2 * 0.94
    return _sig(t1), _sig(t2), _sig(inv)


def migrate_74(cfg, state, prices):
    if state.get("migrated_74"):
        return None
    if not state.get("market", {}).get("regimes"):
        return None   # ждём первый дневной пересчёт (свечи нужны для уровней)
    regs = state["market"]["regimes"]
    need = [CG_IDS[s] for s in TARGETS_USD if CG_IDS[s] not in prices]
    if need:
        try:
            prices = dict(prices, **fetch_prices(need))
        except Exception as e:
            print("[mig74] prices", e, flush=True)
        still = [s for s in TARGETS_USD if not prices.get(CG_IDS[s])]
        tries = state.get("mig74_tries", 0) + 1
        state["mig74_tries"] = tries
        if still and tries < 5:
            return None
    cfg["targets_usd"] = dict(TARGETS_USD)
    cfg["targets"] = {k: round(v / 20300 * 100, 1) for k, v in TARGETS_USD.items()}
    cfg["targets"]["USDT"] = 16
    # старые уровни выхода ETH/LINK и тактический рукав — убрать
    for c in cfg["coins"]:
        if c["symbol"] in ("ETH", "LINK"):
            c["levels"] = [l for l in c.get("levels", []) if l["type"] != "sell"]
    cfg.pop("tactical", None)
    # лестницы по долларовым целям: 50% по рынку, 25% Т1, 25% Т2
    h = cfg.get("holdings", {})
    lad = {}
    msg = []
    for sym, tgt in TARGETS_USD.items():
        p = _price_of(cfg, prices, sym)
        det = regs.get(sym, {}).get("det", {})
        if not p:
            continue
        have = float(h.get(sym, 0) or 0) * p
        budget = max(0, round(tgt - have))
        if sym == "STRK":
            steps = [[0, 100]]
        else:
            steps = [[0, 50], [1, 25], [2, 25]]
        t1, t2, inv = _ladder_levels(sym, p, det) if det else (
            _sig(p * 0.9), _sig(p * 0.8), _sig(p * 0.7))
        prices_map = {0: 0, 1: t1, 2: t2}
        lad[sym] = {"budget": budget, "invalidate": inv, "target_usd": tgt,
                    "steps": [{"price": prices_map[i], "share": s,
                               "usd": round(budget * s / 100), "done": budget == 0}
                              for i, s in steps]}
        if budget:
            msg.append(sym + " $" + str(budget))
    cfg["ladders"] = lad
    _set_ref(cfg, prices)
    cfg.setdefault("swing", {"mode": "paper", "min_conf": 55, "cooldown_days": 5})
    ev = cfg.setdefault("events", [])
    if not any(e.get("sym") == "ARB" and e.get("date") == "2026-09-23" for e in ev):
        ev.append({"sym": "ARB", "date": "2026-09-23", "what": "разлок ~139M ARB (1.4% предложения)"})
    # автотрейлинг на живые позиции без трейлинга
    tr = state.setdefault("trail", {})
    set_tr = []
    for sym, q in h.items():
        if sym in ("USDT",) or float(q or 0) <= 0 or sym in tr:
            continue
        p = _price_of(cfg, prices, sym)
        det = regs.get(sym, {}).get("det", {})
        if p and det.get("atr") and float(q) * p >= 50:
            pct = round(max(trail_floor(sym), min(2.5 * det["atr"] / p * 100, 35.0)), 1)
            tr[sym] = {"pct": pct, "max": p, "auto": True}
            set_tr.append(sym + " -" + str(pct) + "%")
    save_json(CONFIG_FILE, cfg)
    state["migrated_74"] = True
    save_json(STATE_FILE, state)
    return ("✅ v7.4: цели в долларах, лестницы 50/25/25 пересобраны.\n"
            "Докупить: " + (", ".join(msg) or "нечего") +
            "\nТрейлинг по ATR поставлен: " + (", ".join(set_tr) or "нет позиций") +
            "\nСтарые уровни продажи ETH/LINK сняты. Свинг в тестовом режиме.\n"
            "/plan — план, /market — рынок, /swing — свинг")


# ---------- уровни и трейлинг ----------

import os
import sys
import shutil as _sh
import sys as _sys
import hashlib as _hashlib
import subprocess as _sp

MONITOR_PATH = str(BASE / "monitor.py")
BACKUP_PATH = str(BASE / "monitor.bak.py")
CONFIG_BAK = str(BASE / "config.bak.json")


def tg_download_file(token, file_id):
    r = tg(token, "getFile", file_id=file_id)
    if not r or not r.get("ok"):
        return None
    path = r["result"]["file_path"]
    url = "https://api.telegram.org/file/bot" + token + "/" + path
    with urllib.request.urlopen(url, timeout=60) as resp:
        return resp.read()


def apply_code_update(cfg, raw):
    """Проверяем и применяем новый monitor.py, старый сохраняем."""
    try:
        text = raw.decode("utf-8")
    except Exception as e:
        return "Файл не читается как текст: " + str(e), False
    try:
        compile(text, "monitor.py", "exec")
    except SyntaxError as e:
        return ("\u274C В коде ошибка, обновление отменено:\nстрока " +
                str(e.lineno) + ": " + str(e.msg)), False
    for must in ("def main(", "def poll_commands(", "sendMessage"):
        if must not in text:
            return "\u274C Не похоже на монитор (нет " + must + ")", False
    ver = "?"
    for line in text.splitlines():
        if line.startswith("VERSION = "):
            ver = line.split("=", 1)[1].strip().strip('"\'')
            break
    try:
        _sh.copy(MONITOR_PATH, BACKUP_PATH)
        with open(MONITOR_PATH, "w", encoding="utf-8") as f:
            f.write(text)
    except Exception as e:
        return "Не смог записать файл: " + str(e), False
    return ("\u2705 Код принят (v" + ver + "), проверка синтаксиса пройдена.\n"
            "Перезапускаюсь... Если через минуту не отпишусь — /rollback"), True


def apply_config_update(cfg, raw):
    try:
        new = json.loads(raw.decode("utf-8"))
    except Exception as e:
        return "\u274C JSON не разобрался: " + str(e), False
    if "telegram" not in new or "coins" not in new:
        return "\u274C Это не похоже на config.json", False
    try:
        _sh.copy(str(CONFIG_FILE), CONFIG_BAK)
    except Exception:
        pass
    save_json(CONFIG_FILE, new)
    return ("\u2705 Конфиг обновлён: монет " + str(len(new.get("coins", []))) +
            ", позиций " + str(len(new.get("holdings", {}))) +
            ". Перезапускаюсь..."), True


def cmd_rollback(cfg):
    if not os.path.exists(BACKUP_PATH):
        return "Резервной копии нет"
    _sh.copy(BACKUP_PATH, MONITOR_PATH)
    return "\u21A9\uFE0F Откатился на прошлую версию, перезапускаюсь..."


def restart_now():
    """systemd поднимет процесс заново (Restart=always)."""
    time.sleep(2)
    os._exit(0)


# ---------- v7.9: автообновление из GitHub с тремя предохранителями ----------

CAND_PATH = str(BASE / "monitor.cand.py")
UPD_DEFAULT = {"url": "", "auto": True, "hours": 6}
PROBATION_SEC = 600        # 10 минут испытательного срока после обновления
PROBATION_MAX = 3          # столько падений подряд -> автооткат


def upd_cfg(cfg):
    u = cfg.setdefault("update", {})
    for k, v in UPD_DEFAULT.items():
        u.setdefault(k, v)
    return u


def _fetch_text(url, timeout=45):
    req = urllib.request.Request(url, headers={
        "User-Agent": "cm/" + VERSION, "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8")


def _ver_of(text):
    for line in text.splitlines()[:60]:
        if line.startswith("VERSION = "):
            return line.split("=", 1)[1].strip().strip('"\'')
    return "?"


def validate_candidate(text):
    """Предохранитель 1: размер, маркеры, синтаксис."""
    if not (40000 < len(text) < 2000000):
        return "размер файла подозрительный (" + str(len(text)) + " симв.)"
    for must in ("def main(", "def poll_commands(", "sendMessage", "VERSION = "):
        if must not in text:
            return "не похоже на монитор (нет " + must + ")"
    try:
        compile(text, "monitor.py", "exec")
    except SyntaxError as e:
        return "синтаксис, строка " + str(e.lineno) + ": " + str(e.msg)
    return None


def probe_candidate(text):
    """Предохранитель 2: запускаем кандидата отдельным процессом с --check."""
    try:
        with open(CAND_PATH, "w", encoding="utf-8") as f:
            f.write(text)
        p = _sp.run([_sys.executable, CAND_PATH, "--check"],
                    capture_output=True, timeout=90, cwd=str(BASE))
        out = (p.stdout or b"").decode("utf-8", "replace") + \
              (p.stderr or b"").decode("utf-8", "replace")
        if p.returncode == 0 and "SELFCHECK OK" in out:
            return None
        tail = ""
        if out.strip():
            tail = ": " + out.strip().splitlines()[-1][:200]
        return "пробный запуск упал (код " + str(p.returncode) + ")" + tail
    except Exception as e:
        return "пробный запуск не состоялся: " + str(e)[:200]
    finally:
        try:
            os.remove(CAND_PATH)
        except Exception:
            pass


def apply_update(cfg, state, text, src_name="GitHub"):
    """Возвращает (сообщение, перезапускаться ли)."""
    new_ver = _ver_of(text)
    bad = validate_candidate(text)
    if bad:
        return ("\u274C Обновление с " + src_name + " отклонено: " + bad +
                "\nОсталась версия " + VERSION), False
    bad = probe_candidate(text)
    if bad:
        return ("\u274C Обновление v" + new_ver + " отклонено: " + bad +
                "\nОсталась версия " + VERSION), False
    try:
        _sh.copy(MONITOR_PATH, BACKUP_PATH)
        with open(MONITOR_PATH, "w", encoding="utf-8") as f:
            f.write(text)
    except Exception as e:
        return "\u274C Не смог записать файл: " + str(e), False
    state["probation"] = {"t": time.time(), "from": VERSION,
                          "to": new_ver, "tries": 0}
    state["upd_last"] = time.time()
    state["upd_hash"] = _hashlib.sha256(text.encode()).hexdigest()[:16]
    save_json(STATE_FILE, state)
    return ("\u2B06\uFE0F Обновился: v" + VERSION + " \u2192 v" + new_ver +
            " (" + src_name + ")\n"
            "Проверки пройдены: синтаксис, маркеры, пробный запуск.\n"
            "10 минут испытательного срока — если упаду, откачусь сам.\n"
            "Вручную: /rollback"), True


def check_update(cfg, state, force=False):
    """Предохранитель 0: качаем, сравниваем хеш, применяем."""
    u = upd_cfg(cfg)
    url = (u.get("url") or "").strip()
    if not url:
        return ("Ссылка на обновления не задана: /updateurl <URL>"
                if force else None)
    if not force:
        if not u.get("auto"):
            return None
        if time.time() - float(state.get("upd_check", 0)) < \
                float(u.get("hours", 6)) * 3600:
            return None
    state["upd_check"] = time.time()
    save_json(STATE_FILE, state)
    try:
        text = _fetch_text(url)
    except Exception as e:
        return ("Не смог скачать обновление: " + str(e)[:150]) if force else None
    h = _hashlib.sha256(text.encode()).hexdigest()[:16]
    try:
        cur = open(MONITOR_PATH, encoding="utf-8").read()
    except Exception:
        cur = ""
    if h == _hashlib.sha256(cur.encode()).hexdigest()[:16]:
        return ("Обновлений нет, стоит актуальная v" + VERSION) if force else None
    msg, ok = apply_update(cfg, state, text, "GitHub")
    if ok:
        send(cfg, msg)
        restart_now()
    return msg


def probation_watch(cfg, state):
    """Предохранитель 3: новая версия упала -> возвращаем прошлую."""
    p = state.get("probation")
    if not p:
        return None
    age = time.time() - float(p.get("t", 0))
    if age > PROBATION_SEC:
        state.pop("probation", None)
        save_json(STATE_FILE, state)
        return ("\u2705 Версия v" + VERSION + " работает стабильно "
                "10 минут, испытательный срок снят")
    p["tries"] = int(p.get("tries", 0)) + 1
    save_json(STATE_FILE, state)
    if p["tries"] >= PROBATION_MAX:
        state.pop("probation", None)
        save_json(STATE_FILE, state)
        if os.path.exists(BACKUP_PATH):
            _sh.copy(BACKUP_PATH, MONITOR_PATH)
            send(cfg, "\U0001F6A8 Версия v" + str(p.get("to")) +
                 " перезапустилась " + str(p["tries"]) + " раза за 10 минут. "
                 "Откатываюсь на v" + str(p.get("from")) + " автоматически.\n"
                 "Автообновление выключено: /autoupdate on — включить обратно")
            upd_cfg(cfg)["auto"] = False
            save_json(CONFIG_FILE, cfg)
            restart_now()
    return None


def cmd_updateurl(cfg, url):
    u = upd_cfg(cfg)
    if not url.startswith("https://"):
        return "Нужна ссылка https:// на сырой файл monitor.py"
    u["url"] = url
    save_json(CONFIG_FILE, cfg)
    return ("Ссылка обновлений записана.\nПроверить прямо сейчас: /update")


def cmd_autoupdate(cfg, arg):
    u = upd_cfg(cfg)
    if arg in ("on", "вкл", "1"):
        u["auto"] = True
    elif arg in ("off", "выкл", "0"):
        u["auto"] = False
    elif arg.isdigit():
        u["hours"] = int(arg)
    else:
        return ("Автообновление: " + ("ВКЛ" if u.get("auto") else "ВЫКЛ") +
                ", раз в " + str(u.get("hours")) + " ч\n"
                "Ссылка: " + (u.get("url") or "не задана") + "\n"
                "/autoupdate on | off | N (часы)")
    save_json(CONFIG_FILE, cfg)
    return ("Автообновление: " + ("ВКЛ" if u.get("auto") else "ВЫКЛ") +
            ", раз в " + str(u.get("hours")) + " ч")


def has_position(cfg, sym):
    """Есть ли реальный остаток по монете (ядро всегда считаем held)."""
    h = cfg.get("holdings")
    if not h:
        return True
    if cfg.get("groups", {}).get(sym) == "core":
        return True
    return float(h.get(sym, 0) or 0) > 0


def check_levels(cfg, prices, state, now):
    alerts = []
    re_arm = cfg.get("re_arm_pct", 3.0) / 100.0
    fired = state.setdefault("fired", {})
    for c in cfg["coins"]:
        if c.get("paused") or not has_position(cfg, c["symbol"]):
            continue
        p = prices.get(c["coingecko_id"])
        if p is None:
            continue
        for l in c.get("levels", []):
            key = c["coingecko_id"] + ":" + l["type"] + ":" + str(l["price"])
            lp = float(l["price"])
            hit = p >= lp if l["direction"] == "above" else p <= lp
            if key in fired:
                if l["direction"] == "above" and p < lp * (1 - re_arm):
                    del fired[key]
                elif l["direction"] == "below" and p > lp * (1 + re_arm):
                    del fired[key]
                continue
            if hit:
                fired[key] = now
                ic = "\U0001F534" if l["type"] == "emergency" else "\U0001F7E2"
                alerts.append(ic + " <b>" + c["symbol"] + "</b> = $" + fmt(p) +
                              "\nУровень " + l["direction"] + " $" + fmt(lp) +
                              "\n\U0001F449 " + l["action"])
    return alerts


def check_trailing(cfg, prices, state):
    alerts = []
    for sym, tr in list(state.get("trail", {}).items()):
        c = find_coin(cfg, sym)
        p = prices.get(c["coingecko_id"]) if c else None
        if p is None:
            continue
        if p > tr["max"]:
            tr["max"] = p
        elif p <= tr["max"] * (1 - tr["pct"] / 100.0):
            alerts.append("\U0001F534 <b>" + sym + "</b> трейлинг: $" +
                          fmt(p) + " (-" + str(tr["pct"]) + "% от $" +
                          fmt(tr["max"]) + ")\n\U0001F449 Продать остаток " +
                          sym)
            del state["trail"][sym]
    return alerts


def check_near_stop(cfg, prices, state):
    """Асимметрия: цена близко к аварийному, а до цели далеко -> предупредить."""
    pct = cfg.get("near_stop_pct", 5.0)
    fired = state.setdefault("near_fired", {})
    now_ts = time.time()
    groups = cfg.get("groups", {})
    alerts = []
    for c in cfg["coins"]:
        sym = c["symbol"]
        if groups.get(sym) == "core" or not has_position(cfg, sym):
            continue
        p = prices.get(c["coingecko_id"])
        if p is None:
            continue
        stops = [float(l["price"]) for l in c.get("levels", [])
                 if l["type"] == "emergency" and l["direction"] == "below"]
        sells = [float(l["price"]) for l in c.get("levels", [])
                 if l["type"] == "sell" and l["direction"] == "above"]
        if not stops:
            continue
        stop = max(stops)
        to_stop = (p / stop - 1) * 100
        if to_stop < 0 or to_stop > pct:
            if to_stop > pct * 1.6:
                fired.pop(sym, None)
            continue
        if now_ts - fired.get(sym, 0) < 21600:  # не чаще раза в 6 часов
            continue
        fired[sym] = now_ts
        qty = cfg.get("holdings", {}).get(sym)
        val = (" (~$" + str(round(float(qty) * p)) + ")") if qty else ""
        line = ["\u26A0\uFE0F <b>" + sym + "</b> = $" + fmt(p) + val,
                "До аварийного $" + fmt(stop) + ": " + str(round(to_stop, 1)) + "%"]
        if sells:
            target = min(sells)
            to_target = (target / p - 1) * 100
            line.append("До цели $" + fmt(target) + ": +" +
                        str(round(to_target, 1)) + "%")
            ratio = to_target / max(to_stop, 0.1)
            line.append("Асимметрия " + str(round(ratio, 1)) +
                        ":1 против ожидания")
        line.append("\U0001F449 Вероятнее сработает стоп, чем цель. "
                    "Продать по рынку сейчас выгоднее, чем ждать пробоя вниз")
        alerts.append("\n".join(line))
    save_json(STATE_FILE, state)
    return alerts


def check_tactical(cfg, prices, state):
    """Тактический рукав: триггер только по закрытию дня (UTC), не по касанию."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    last = state.get("last_price", {})
    for c in cfg["coins"]:
        p = prices.get(c["coingecko_id"])
        if p is not None:
            last[c["symbol"]] = p
    state["last_price"] = last
    prev_day = state.get("day")
    if prev_day is None:
        state["day"] = today
        save_json(STATE_FILE, state)
        return []
    if prev_day == today:
        return []
    # день сменился -> last_price содержит цену закрытия прошлого дня
    closes = dict(state.get("close_snapshot", last))
    state["day"] = today
    alerts = []
    for t in cfg.get("tactical", []):
        sym = t["symbol"]
        cp = closes.get(sym)
        if cp is None:
            continue
        if cp < float(t["trigger"]):
            entries = " / ".join("$" + fmt(x) for x in t.get("entries", []))
            alerts.append("\U0001F7E0 ТАКТИЧЕСКИЙ СИГНАЛ: " + sym +
                          " закрыл день на $" + fmt(cp) + " ниже $" +
                          fmt(t["trigger"]) + "\n\U0001F449 Продать тактический "
                          "транш " + sym + ". Обратный вход: " + entries +
                          "\nЕсли цена вернётся выше $" + fmt(t["trigger"]) +
                          " без захода в зону входа — откупаем обратно (правило пилы)")
        else:
            alerts.append("\u2705 " + sym + ": день закрыт на $" + fmt(cp) +
                          " выше $" + fmt(t["trigger"]) + " — держим")
    state["close_snapshot"] = dict(last)
    save_json(STATE_FILE, state)
    return alerts


def selfcheck():
    """Кандидат запускается с --check перед установкой. Сеть не трогаем."""
    try:
        c = load_json(CONFIG_FILE, None)
        if not c or "coins" not in c or "telegram" not in c:
            print("SELFCHECK FAIL: config"); return 2
        s = load_json(STATE_FILE, {})
        r = handle(c, dict(s), {}, "/version")
        if not r or VERSION not in str(r):
            print("SELFCHECK FAIL: /version -> " + str(r)[:150]); return 3
        if not HELP or "/plan" not in HELP:
            print("SELFCHECK FAIL: HELP"); return 4
        coins_markup()
        print("SELFCHECK OK " + VERSION)
        return 0
    except Exception as e:
        print("SELFCHECK FAIL: " + repr(e)[:200])
        return 5


def main():
    if "--check" in sys.argv:
        os._exit(selfcheck())
    cfg = load_json(CONFIG_FILE, None)
    if not cfg:
        print("[!] Нет config.json")
        return
    state = load_json(STATE_FILE, {})
    state.setdefault("started", time.time())
    interval = cfg.get("poll_seconds", 60)
    send(cfg, "\u2705 МОНИТОР v" + VERSION + " запущен: " + str(len(cfg["coins"])) +
         " монет. Кнопки внизу экрана, /menu — показать снова\n"
         "Первый расчёт фаз и лестниц — в течение 2 минут", keyboard=True)
    err = 0
    last_prices = {}
    while True:
        try:
            cfg = load_json(CONFIG_FILE, cfg)
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            prices = fetch_prices([c["coingecko_id"] for c in cfg["coins"]])
            err = 0
            last_prices = prices
            mig = migrate_73(cfg, state)
            if mig:
                send(cfg, mig, keyboard=True)
            for a in daily_recompute(cfg, state):
                send(cfg, a)
            mig = migrate_74(cfg, state, prices)
            if mig:
                send(cfg, mig, keyboard=True)
            maybe_snapshot(cfg, state, prices)
            for a in check_levels(cfg, prices, state, now) + \
                    check_ladders(cfg, prices, state, now) + \
                    check_trailing(cfg, prices, state) + \
                    check_weekly_break(cfg, prices, state) + \
                    check_level_drift(cfg, state, prices) + \
                    positioning_check(cfg, state) + \
                    swing_check(cfg, state, prices):
                print("[ALERT]", a)
                send(cfg, a)
            poll_commands(cfg, state, prices)
            d = maybe_digest(cfg, state, prices)
            if d:
                send(cfg, "\U0001F4CA Дайджест\n" + d)
            hb = maybe_heartbeat(cfg, state)
            if hb:
                send(cfg, hb)
            bk = maybe_backup(cfg, state)
            if bk:
                send(cfg, bk)
            fw = maybe_feed(cfg, state)
            if fw:
                send(cfg, fw)
            lv = maybe_levels_recalc(cfg, state, prices)
            if lv:
                send(cfg, lv)
            pw = probation_watch(cfg, state)
            if pw:
                send(cfg, pw)
            check_update(cfg, state)
            fd = maybe_feed_digest(cfg, state, prices)
            if fd:
                send(cfg, "\U0001F5DE\uFE0F Утренняя сводка по каналам\n" + fd)
            save_json(STATE_FILE, state)
            print("[" + now + "] " + "  ".join(
                c["symbol"] + ":" + str(prices.get(c["coingecko_id"], "-"))
                for c in cfg["coins"]), flush=True)
        except Exception as e:
            err += 1
            print("[!]", err, e)
            if err == 10:
                send(cfg, "\u26A0\uFE0F 10 ошибок подряд, проверь сервер")
        # до следующей проверки цен слушаем Telegram: ответ на кнопки за 1-2 сек
        end = time.time() + interval
        while True:
            left = end - time.time()
            if left <= 1:
                break
            try:
                poll_commands(cfg, state, last_prices, wait=min(left, 20))
                save_json(STATE_FILE, state)
            except Exception as e:
                print("[poll]", e, flush=True)
                time.sleep(min(left, 5))


if __name__ == "__main__":
    main()
