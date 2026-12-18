#!/usr/bin/env python3
"""CRYPTO MONITOR v7.4: каналы + лестницы + фазы/ATR + фандинг/L-S + TOTAL3 + свинг (тест).
Старое: зрение + Sonnet + алерты + команды + трейлинг + журнал + статистика + пульс."""
import json, math, re, time, urllib.request, urllib.parse
from datetime import datetime, timezone, timedelta
from pathlib import Path

BASE = Path(__file__).parent
CONFIG_FILE = BASE / "config.json"
STATE_FILE = BASE / "state.json"
VERSION = "10.30"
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
    "keyboard": [["\U0001F4C5 Сегодня", "\U0001F5DE\uFE0F Сводка", "\U0001F4BC Портфель"],
                 ["\U0001FA99 Монеты", "\U0001F4C8 Уровни", "\U0001F9ED Трекер"],
                 ["\U0001F30D Рынок", "\U0001F504 Свинг", "\u2699\uFE0F Ещё"],
                 ["\U0001F3E6 Биржа"]],
    "resize_keyboard": True, "is_persistent": True}, ensure_ascii=False)

BTN = {"Сегодня": "/today", "План": "/plan", "Сводка": "/feedlast", "Монеты": "/coins",
       "Портфель": "/portfolio", "Уровни": "/levels", "Ещё": "/more",
       "Рынок": "/market", "Свинг": "/swing", "Трекер": "/tracker", "Биржа": "/signals open"}


def send(cfg, text, keyboard=False):
    """Возвращает message_id последнего отправленного куска (или None)."""
    tok = cfg["telegram"]["bot_token"]
    cid = cfg["telegram"]["chat_id"]
    mid = None
    chunks, cur = [], ""
    units, buf = [], None              # v10.9: блок <pre>…</pre> не режем между сообщениями
    for line in (text or "").split("\n"):
        if buf is not None:
            buf += "\n" + line
            if "</pre>" in line:
                units.append(buf)
                buf = None
        elif "<pre>" in line and "</pre>" not in line:
            buf = line
        else:
            units.append(line)
    if buf is not None:
        units.append(buf)
    for line in units:
        if cur and len(cur) + len(line) + 1 > 3800:
            chunks.append(cur)
            cur = ""
        cur = (cur + "\n" + line) if cur else line
        while len(cur) > 3800:
            chunks.append(cur[:3800])
            cur = cur[3800:]
    chunks.append(cur)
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
            r = r2
        try:
            mid = r["result"]["message_id"]
        except Exception:
            pass
    return mid


def edit_msg(cfg, mid, text):
    """Переписать уже отправленное сообщение. True, если получилось."""
    tok = cfg["telegram"]["bot_token"]
    r = tg(tok, "editMessageText", chat_id=cfg["telegram"]["chat_id"],
           message_id=mid, text=text[:3800], parse_mode="HTML")
    if not r or not r.get("ok"):
        plain = text[:3800].replace("<b>", "").replace("</b>", "")
        plain = plain.replace("<", "(").replace(">", ")")
        r = tg(tok, "editMessageText", chat_id=cfg["telegram"]["chat_id"],
               message_id=mid, text=plain)
    return bool(r and r.get("ok"))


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
        sym = ALIASES.get(sym, sym)
        q = a.get("qty")
        if not sym or q is None:
            continue
        try:
            q = float(q)
        except (TypeError, ValueError):
            continue
        tg_ = cfg.get("targets_usd", TARGETS_USD)
        if sym == "BTC" and "BTC" not in tg_ and not float(h.get("BTC", 0) or 0):
            continue                     # «0.234 BTC» под балансом — итог, не монета
        if q <= 0 and sym not in h:
            continue
        seen.add(sym)
        old = h.get(sym)
        ledger_adj(cfg, sym, q - float(old or 0), "скрин портфеля")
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
            if got_sym not in tr and not ladder_complete(cfg, got_sym):
                notes.append("\U0001F6E1 Трейлинг " + got_sym + " включится сам, когда "
                             "наберётся лестница. Пока защищает уровень слома")
            elif got_sym not in tr:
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
    if not x:
        return None
    s = str(x).upper().strip()
    return ALIASES.get(s, s)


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
    sent_sym, got_sym = _up(sent_sym), _up(got_sym)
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
        if leg.get("mid"):      # перепишем «жду вторую половину», чтобы не путало
            out = "__EDIT__" + str(leg["mid"]) + "\n" + out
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


def _jline(e):
    """Строка журнала для ИИ: продажи (pct) и сделки со скрина (qty)."""
    try:
        if e.get("pct"):
            what = "-" + str(e["pct"]) + "%"
        else:
            what = str(e.get("qty", "?")) + " шт"
        if e.get("got_qty"):
            what += " -> " + str(e["got_qty"]) + " " + str(e.get("got_sym", ""))
        pr = (" @ $" + fmt(e["price"])) if e.get("price") else ""
        return str(e.get("t", ""))[:16] + " " + str(e.get("sym", "?")) + " " + what + pr
    except Exception:
        return str(e)[:80]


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
        ledger_adj(cfg, sym, -float(h.get(sym, 0) or 0), "/qty 0")
        h.pop(sym, None)
        save_json(CONFIG_FILE, cfg)
        return "Убрал " + sym + " из портфеля"
    ledger_adj(cfg, sym, float(qty) - float(h.get(sym, 0) or 0), "/qty")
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


HELP = ("\U0001F4C5 /today — ЧТО ДЕЛАТЬ СЕГОДНЯ (главная команда)\n"
        "/quiet off|on — вся аналитика в чат / только важное\n"
        "/target — цели по монетам, /target SYM СУММА — изменить\n\n"
        "СДЕЛКИ: присылай скрин из SafePal — бот запишет, закроет транш лестницы и поставит трейлинг. "
        "Видна только одна половина обмена — пришли вторым скрином вторую, бот склеит.\n"
        "Вручную: /trade ОТДАЛ КОЛ-ВО ПОЛУЧИЛ КОЛ-ВО (/trade USDT 1000 ETH 0.3686438)\n"
        "/undo — откатить последнюю сделку, /confirm и /cancel — на спорную\n\n"
        "/plan — план входа по 14 монетам\n"
        "/market — слой 0: фаза BTC, ширина, TOTAL3, события\n"
        "/cycle — цикл BTC: AHR999 и MVRV Z (on|off|now)\n"
        "/health — проверка данных, /tests — тесты логики\n"
        "/signals — тестовый счёт сигналов ММ, /bingx — баланс BingX, /ip — IP сервера\n"
        "/gridscan — подбор монет под грид из топ-100\n"
        "/pnl — результат и цена входа по монетам, /cost — цена покупки\n"
        "/mm — часть ММ против портфеля ММ (входы, P&L, их уровни фиксации)\n"
        "/tracker (кнопка «Трекер») — наши страницы ММ и Algrtm на движке трекера Никиты; /tracker name НАЗВАНИЕ\n"
        "/regime [now] — фазы по монетам, /score — счёт фаз\n"
        "/pos [now] — фандинг, OI, доля лонгов\n"
        "/swing [SYM|now|paper|live|off|conf N] — свинг-модуль, /sscore — счёт\n"
        "/paper [v1…v6|off|on|reset] — бумажный тест 6 стратегий, отчёт в 09:00\n"
        "/event add SYM ГГГГ-ММ-ДД текст — календарь разлоков, /events\n"
        "/drift N — порог авто-пересчёта уровней по монете (по умолчанию 20%)\n"
        "/trails — все активные трейлинги, /trail SYM — поставить по ATR (2.5×),\n"
        "  /trail SYM 15 — вручную, /untrail SYM — снять\n"
        "/card SYM — карточка монеты\n"
        "/levels [apply|drop|now] — уровни лестниц\n"
        "/bought SYM N — отметить транш исполненным\n"
        "/status — уровни и цены\n"
        "/set SYM sell|stop ЦЕНА — задать уровень\n"
        "/add SYM coingecko_id — добавить монету\n"
        "/del SYM — убрать монету\n"
        "/pause SYM, /resume SYM\n"

        "/sold SYM ПРОЦЕНТ ЦЕНА — записать продажу\n"
        "/portfolio — портфель + сводка таблицей (покупка / текущая / P&L)\n"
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
        if cmd in ("trails", "trail") and not a:
            return cmd_trails(cfg, state, prices)
        if cmd == "trail" and len(a) in (1, 2):
            c = find_coin(cfg, a[0])
            pr = prices.get(c["coingecko_id"]) if c else None
            return cmd_trail(state, cfg, a[0], a[1] if len(a) == 2 else None, pr)
        if cmd == "untrail" and len(a) == 1:
            state.get("trail", {}).pop(a[0].upper(), None)
            save_json(STATE_FILE, state)
            return "Трейлинг " + a[0].upper() + " снят"
        if cmd == "pnl":
            return cmd_pnl(cfg, state, prices)
        if cmd == "mm":
            return cmd_mm(cfg, state, prices)
        if cmd == "tracker":
            return cmd_tracker(cfg, state, prices, a)
        if cmd == "cost":
            return cmd_cost(cfg, state, a)
        if cmd == "gridscan":
            return cmd_gridscan(cfg, state, a)
        if cmd == "signals":
            return cmd_signals(cfg, state, a)
        if cmd == "bingx":
            return cmd_bingx(cfg, state, a)
        if cmd == "ip":
            return cmd_ip()
        if cmd == "health":
            return cmd_health(cfg, state, prices)
        if cmd == "tests":
            return cmd_tests()
        if cmd == "cycle":
            return cmd_cycle(cfg, state, prices, a[0].lower() if a else "")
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
        if cmd == "paper":
            return cmd_paper(cfg, state, a)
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
            return cmd_portfolio_tbl(cfg, state, prices)
        if cmd == "export":
            return cmd_export(cfg, state)
        if cmd == "import" and a:
            return cmd_import(cfg, state, text.split(None, 1)[1]
                              .replace("BACKUP", "", 1).strip())
        if cmd == "journal":
            return cmd_journal(state)
        if cmd in ("target", "targets", "цель"):
            return cmd_target(cfg, state, prices, a)
        if cmd in ("today", "сегодня"):
            return cmd_today(cfg, state, prices)
        if cmd == "quiet":
            cfg["quiet"] = not (a and a[0].lower() in ("off", "выкл", "0"))
            save_json(CONFIG_FILE, cfg)
            return ("Тихий режим ВКЛ: пишу только про сделки, слом и свинг" if cfg["quiet"]
                    else "Тихий режим ВЫКЛ: вся аналитика снова в чате")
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
            return cmd_levels(cfg, state, prices)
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
            elif name.endswith((".html", ".htm")):
                txt, ok = apply_mm_html(cfg, raw), False
                if TRACKER_FILE.exists() and txt.startswith("\u2705"):
                    send(cfg, txt)
                    sent_, errs_ = send_trackers(cfg, state, prices, "собран из трекера Никиты")
                    txt = ("Файлы трекера: " + ", ".join(sent_)) if sent_ else ("\u26A0\uFE0F " + "; ".join(errs_))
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
                txt, ok = ("Пришли monitor.py, config.json, context.txt или трекер ММ (.html)", False)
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
                txt = analyze_trade_photo(cfg, state, img,
                                          msg.get("caption", ""))
                if txt.startswith("__EDIT__"):
                    head, _, body = txt[len("__EDIT__"):].partition("\n")
                    if not edit_msg(cfg, head.strip(), body):
                        send(cfg, body)
                else:
                    mid = send(cfg, txt)
                    # запомнили сообщение «жду вторую половину»
                    if mid and txt.startswith("\u23F3") and state.get("leg"):
                        state["leg"]["mid"] = mid
                        save_json(STATE_FILE, state)
            else:
                send(cfg, "Не смог скачать фото, пришли ещё раз")
            continue
        if (msg.get("text") or "").strip().lower().startswith("/bingx ") and \
                len((msg.get("text") or "").split()) == 3:
            tg(token, "deleteMessage", chat_id=cfg["telegram"]["chat_id"],
               message_id=msg.get("message_id"))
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


METRICS_GUIDE = """КАК ЧИТАТЬ МЕТРИКИ ИЗ ПОСТОВ (правила интерпретации, не сигналы сами по себе):
- RSI: >70 перегрев, <30 перепроданность; это «внимание», не разворот. Дивергенции значимы только в тренде, в боковике шум.
- MACD: гистограмма >0 и растёт — бычий импульс; падает — импульс слабеет. Смотреть 1D/1W; на 1H много ложных; в боковике пилит.
- Funding: +0.01%/8ч норма, ≥+0.05% дорого (лонги перегреты), отрицательный — перекос в шорт. Сильный рост при нейтральном FR = рост через спот, устойчивее.
- Open Interest читать только с ценой: цена↑ OI↑ здоровый рост; цена↑ OI↓ шорт-сквиз, слабо; цена↓ OI↑ новые шорты; цена↓ OI↓ капитуляция лонгов.
- L/S (топ-аккаунты) — контр-индикатор: >2.5 часто локальная вершина, <0.5 часто локальное дно.
- MVRV Z: <0 дно цикла, 0–2 накопление/ранний бык, 2–5 бычья фаза, >5 перегрев; пики цикла снижаются (13→11→7). Зонный, не точка входа.
- AHR999: <0.45 набирать на полную, 0.45–1.2 обычный DCA, >1.2 новые деньги не вкладывать, >3 фиксировать. Важен переход между зонами.
- Puell: <0.5 капитуляция майнеров (исторические дна), >4 эйфория. Reserve Risk: <0.002 лучшая зона входа на 2–4 года, >0.02 LTH продают.
- Realized Price: пробой STH RP снизу вверх дневным закрытием — бычья активация; закрытие ниже LTH RP — структурный медвежий рынок.
- LTH Supply / Hodler Net Position: долгосрочники копят в медвежке и раздают на пиках; разворот их тренда опережает цикл на 3–6 мес.
- Майнеры: баланс стабильно −1000 BTC/д — капитуляция, дно близко; продают на росте — вершина.
- HL Whale Skew: >+10% киты перегружены лонгом (часто перед откатом), <−10% — перед отскоком; skew падает при росте цены — разгрузка.
- ETF flows: 5+ дней притоков подряд — сильный бычий структурный сигнал, 5+ дней оттоков — медвежий. Coinbase Premium: + при росте — США подтверждают; − при росте — ралли не американское, риск.
- Exchange flows: отток с бирж при росте — сильнейший бычий; приток при падении — паника. stETH supply растёт — долгосрочный интерес к ETH.
ВСЁ ЭТО — метрики BTC/ETH, на альты влияют косвенно. Не выдавай одну метрику за сигнал сделки; называй противоречия между ними прямо.
Порядок решений бота не меняется: лестницы, цели и уровни важнее любой метрики из постов."""


def _ask_claude_raw(cfg, question, prices, state, max_tokens=1200):
    api_key = cfg.get("anthropic", {}).get("api_key")
    if not api_key:
        return "ИИ не настроен (нет api_key)"
    try:
        context = CONTEXT_FILE.read_text(encoding="utf-8")
    except Exception:
        context = "Ты крипто-ассистент. Отвечай кратко, по-русски."
    context += "\n\n" + METRICS_GUIDE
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
        tgt_ = cfg.get("targets_usd", TARGETS_USD).get(sym)
        _sl = {"mm": "часть ММ, ", "own": "часть Algrtm, "}.get(sleeve_of(cfg, sym), "")
        if sym in STABLES:
            g = "кэш"
        elif is_hold(cfg, sym):
            g = _sl + "ДЕРЖИМ: не докупать и не продавать"
        elif tgt_:
            pct_ = (float(q) * p / tgt_ * 100) if p else 0
            g = (_sl + "НАБОР по лестнице, " + str(round(pct_)) + "% цели $" + str(tgt_) +
                 (" — ПЕРЕБОР, подрезать до цели" if pct_ > 130 else ""))
            if pct_ > 130 and p:
                sell_left.append(sym + " излишек ~$" + str(round(float(q) * p - tgt_)))
        else:
            g = "вне плана — продать"
            if p and float(q) * p > 50:
                sell_left.append(sym + " ~$" + str(round(float(q) * p)))
        hl.append(sym + ": " + fmt(float(q)) + usd + " [" + g + "]")
    tech = tech_stats(cfg, state)
    tlines = []
    for sym, t in tech.items():
        tlines.append(sym + ": RSI14(4h)=" + str(t["rsi"]) +
                      ", от хая 7д " + str(t["from_h7"]) + "%" +
                      ", от хая 30д " + str(t["from_h30"]) + "%" +
                      ", лоу 7д $" + fmt(t["l7"]) + ", хай 7д $" + fmt(t["h7"]))
    j = state.get("journal", [])[-10:]
    jt = "\n".join(_jline(e) for e in j) or "пусто"
    tr = {s_: v for s_, v in state.get("trail", {}).items()
          if not v.get("auto") or ladder_complete(cfg, s_)}       # только активные
    trt = ("; ".join(s_ + " -" + str(v["pct"]) + "% max $" + fmt(v["max"])
                     for s_, v in tr.items()) or "нет") + \
        " (авто-трейлинги на ненабранных лестницах ВЫКЛЮЧЕНЫ — по ним не продавать)"
    lad_lines = []
    for s_, lad in sorted(cfg.get("ladders", {}).items()):
        p_ = _price_of(cfg, prices, s_)
        if not p_:
            continue
        try:
            usd_, due_, hit_, gap_, have_, res_ = ladder_buy_now(cfg, s_, lad, p_)
        except Exception:
            continue
        st_ = []
        for i_, st in enumerate(lad.get("steps", [])):
            if not float(st.get("usd", 0) or 0) and not st.get("done"):
                continue
            nm = "рынок" if not st.get("price") else "Т" + str(i_) + " $" + fmt(st["price"])
            st_.append(nm + (" куплен" if st.get("done") else
                             " $" + str(round(float(st["usd"]))) +
                             (" ПОРА" if (not st.get("price") or p_ <= float(st["price"])) else " ждёт")))
        lad_lines.append(s_ + " $" + fmt(p_) + ": " + ", ".join(st_) +
                         " | слом $" + fmt(lad.get("invalidate", 0)) +
                         (" | ПАУЗА" if lad.get("paused") else "") +
                         (" | КУПИТЬ СЕЙЧАС $" + str(round(usd_)) if usd_ >= 20 and not lad.get("paused") else ""))
    user = ("ФАКТИЧЕСКИЕ ОСТАТКИ СЕЙЧАС (это истина, игнорируй любые прошлые "
            "списки позиций):\n" + "\n".join(hl) +
            "\n\nАКТУАЛЬНАЯ СТРАТЕГИЯ (важнее любых старых планов выхода и постов): "
            "все монеты с целью в $ — в фазе НАБОРА лестницей до цели. Падение монеты к "
            "уровням Т1/Т2 — повод ДОКУПИТЬ по лестнице, а не продавать. Продажа только: "
            "монета вне плана; излишек сверх 130% цели (подрезать до цели); недельное "
            "закрытие ниже слома; сработавший АКТИВНЫЙ трейлинг; свинг-сигнал бота. "
            "Никогда не советуй закрыть монету из плана «на отскоке» и не называй её "
            "«из старого плана выхода»." +
            "\n\nЛЕСТНИЦЫ СЕЙЧАС:\n" + ("\n".join(lad_lines) or "нет") +
            "\n\nК ПРОДАЖЕ ПО ПЛАНУ: " +
            (", ".join(sell_left) if sell_left else "ничего") +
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


def ask_claude(cfg, question, prices, state, max_tokens=1200):
    """ИИ-ответ + проверка бота: ИИ не может противоречить плану молча."""
    out = _ask_claude_raw(cfg, question, prices, state, max_tokens)
    try:
        out = ai_guard(cfg, state, prices, out)
    except Exception as e:
        print("[guard]", e, flush=True)
    return out


# ---------- v10.1: проверка текста ИИ против плана ----------
SELL_WORDS = re.compile(r"(прода[тжйв]\w*|закрыть|закрой\w*|закрыва\w*|сократ\w*|выйти|выходи\w*|"
                        r"фиксир\w*|скинуть|скинь|слить|слей|избав\w*)", re.I)
NO_BUY_WORDS = re.compile(r"((нет|не\s+требует|не\s+нужн\w*)[^.\n]{0,40}(докуп\w*|покуп\w*)|"
                          r"(докуп\w*|покуп\w*)[^.\n]{0,40}\bнет\b)", re.I)


def _sym_names(sym):
    names = [sym] + [a for a, t in ALIASES.items() if t == sym]
    if sym == "HPOS":
        names += ["HarryPotter", "Гарри"]
    return names


def sell_allowed(cfg, state, prices, sym):
    """Можно ли по плану продавать монету. (да/нет, причина)."""
    tgt = float(cfg.get("targets_usd", TARGETS_USD).get(sym) or 0)
    if tgt <= 0:
        return True, "вне плана"
    p = _price_of(cfg, prices, sym)
    q = float(cfg.get("holdings", {}).get(sym, 0) or 0)
    if p and q * p > tgt * 1.3:
        return True, "перебор"
    lad = cfg.get("ladders", {}).get(sym) or {}
    if p and lad.get("invalidate") and p < float(lad["invalidate"]):
        return True, "ниже слома"
    tr = state.get("trail", {}).get(sym)
    if tr and (not tr.get("auto") or ladder_complete(cfg, sym)):
        return True, "активный трейлинг"
    return False, ("в наборе, " + str(round(q * p / tgt * 100)) + "% цели") if p else "в наборе"


def due_buys(cfg, prices):
    out = []
    for sym, lad in sorted(cfg.get("ladders", {}).items()):
        if lad.get("paused"):
            continue
        p = _price_of(cfg, prices, sym)
        if not p:
            continue
        try:
            usd = ladder_buy_now(cfg, sym, lad, p)[0]
        except Exception:
            continue
        if usd >= 20:
            out.append((sym, round(usd)))
    return out


def ai_guard(cfg, state, prices, text):
    """Ищет в ответе ИИ советы, противоречащие плану, и дописывает поправку."""
    if not text or text.startswith("\u26A0\uFE0F ИИ недоступен"):
        return text
    tg = cfg.get("targets_usd", TARGETS_USD)
    bad = {}
    clauses = []
    for line in text.split("\n"):
        if not line.startswith("TRADE:"):
            clauses += re.split(r"[.!?](?=\s|$)", line)
    for line in clauses:
        for m in SELL_WORDS.finditer(line):
            pre = line[max(0, m.start() - 15):m.start()].lower()
            if re.search(r"\bне\b|\bнельзя\b|\bбез\b", pre):
                continue
            for sym in tg:
                if any(re.search(r"(?<![A-Za-zА-Яа-я0-9])" + re.escape(n) + r"(?![A-Za-zА-Яа-я0-9])",
                                 line, re.I) for n in _sym_names(sym)):
                    ok, why = sell_allowed(cfg, state, prices, sym)
                    if not ok:
                        bad[sym] = why
    notes = []
    if bad:
        notes.append("\U0001F6E1 <b>Проверка бота:</b> ИИ выше предлагает продать " +
                     ", ".join(sorted(bad)) + ". По плану эти монеты в НАБОРЕ (" +
                     "; ".join(k + " — " + v for k, v in sorted(bad.items())) +
                     ") — не продавай. Продажа по плану: перебор >130% цели, слом, "
                     "активный трейлинг. Что делать — «📅 Сегодня»")
    due = due_buys(cfg, prices)
    if due and NO_BUY_WORDS.search(text):
        notes.append("\U0001F6E1 <b>Проверка бота:</b> по лестницам сейчас пора: " +
                     ", ".join(s_ + " $" + str(u) for s_, u in due))
    if notes:
        state.setdefault("guard_log", []).append(
            {"t": datetime.now(timezone.utc).isoformat(timespec="seconds"),
             "bad": sorted(bad), "due": bool(due and NO_BUY_WORDS.search(text))})
        state["guard_log"] = state["guard_log"][-50:]
        return text + "\n\n" + "\n".join(notes)
    return text


# ---------- v10.1: ежедневная проверка целостности данных ----------
def health_check(cfg, state, prices):
    issues = []
    tg = cfg.get("targets_usd", TARGETS_USD)
    h = cfg.get("holdings", {})
    lads = cfg.get("ladders", {})
    if float(h.get("USDT", 0) or 0) < 0:
        issues.append("USDT отрицательный — сверь кошелёк скрином")
    for sym, g in cfg.get("groups", {}).items():
        if sym in tg and g not in ("core", "cash"):
            issues.append(sym + ": старая метка «" + str(g) + "» у монеты из плана")
    for sym, tgt in tg.items():
        p = _price_of(cfg, prices, sym)
        if not p:
            if float(h.get(sym, 0) or 0) > 0:
                issues.append(sym + ": нет цены — позиция не считается")
            continue
        have = float(h.get(sym, 0) or 0) * p
        if is_hold(cfg, sym):           # v10.19: «держим» — лестница на паузе, не проверяем
            continue
        lad = lads.get(sym)
        if not lad:
            if have < float(tgt) * 0.95:
                issues.append(sym + ": есть цель $" + str(tgt) + ", но нет лестницы → /target " +
                              sym + " " + str(tgt))
            continue
        steps = lad.get("steps", [])
        pr = [float(st["price"]) for st in steps if st.get("price")]
        inv = float(lad.get("invalidate", 0) or 0)
        if any(pr[i] <= pr[i + 1] for i in range(len(pr) - 1)):
            issues.append(sym + ": уровни не по порядку (Т1 должен быть выше Т2)")
        if pr and inv and inv >= min(pr):
            issues.append(sym + ": слом $" + fmt(inv) + " не ниже Т2 $" + fmt(min(pr)))
        left = sum(float(st.get("usd", 0) or 0) for st in steps if not st.get("done"))
        gap = max(0.0, float(tgt) - have)
        if left > gap + max(50.0, float(tgt) * 0.2):
            issues.append(sym + ": лестница ждёт $" + str(round(left)) + ", а до цели $" +
                          str(round(gap)) + " → /target " + sym + " " + str(tgt))
        tr = state.get("trail", {}).get(sym)
        if tr and not tr.get("auto") and not ladder_complete(cfg, sym):
            issues.append(sym + ": ручной трейлинг на ненабранной лестнице — может продать "
                          "в фазе набора (/untrail " + sym + ")")
    for sym in lads:
        if sym not in tg:
            issues.append(sym + ": лестница без цели")
    return issues


def cmd_health(cfg, state, prices):
    iss = health_check(cfg, state, prices)
    g = state.get("guard_log", [])[-5:]
    out = ["\U0001FA7A <b>ПРОВЕРКА ДАННЫХ</b>"]
    out += (["\u2705 расхождений нет"] if not iss else ["\u26A0\uFE0F " + x for x in iss])
    if g:
        out.append("\nПоследние поправки ИИ: " + "; ".join(
            e["t"][5:16] + " " + (",".join(e["bad"]) or "докупки") for e in g))
    out.append("\nТесты логики: /tests")
    return "\n".join(out)


def maybe_health(cfg, state, prices):
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if state.get("health_day") == day:
        return None
    state["health_day"] = day
    iss = health_check(cfg, state, prices)
    sig = "|".join(sorted(iss))
    if not iss or sig == state.get("health_sig"):
        state["health_sig"] = sig
        return None
    state["health_sig"] = sig
    return "\U0001FA7A <b>Проверка данных нашла:</b>\n" + "\n".join("• " + x for x in iss)


# ---------- v10.1: регрессионные тесты (каждый — прошлый баг) ----------
def run_regression():
    """Синтетический портфель во временной папке, без сети. Возвращает [(имя, ок, детали)]."""
    import tempfile
    g = globals()
    keep = {k: g[k] for k in ("CONFIG_FILE", "STATE_FILE", "TRACKER_FILE", "tg_send_document", "fetch_market", "fetch_prices", "fetch_daily",
                              "_get", "send", "_fetch_text", "MONITOR_PATH", "apply_update",
                              "restart_now")}
    keep_cycle = dict(_CYCLE)
    tmp = tempfile.mkdtemp(prefix="bt_")
    res = []
    try:
        g["CONFIG_FILE"] = Path(tmp) / "config.json"
        g["STATE_FILE"] = Path(tmp) / "state.json"
        g["TRACKER_FILE"] = Path(tmp) / "mm_tracker.html"
        g["tg_send_document"] = lambda *a, **k: True
        g["fetch_market"] = lambda *a, **k: {}
        g["MONITOR_PATH"] = str(Path(tmp) / "monitor.py")
        Path(g["MONITOR_PATH"]).write_text("VERSION = \"" + VERSION + "\"\n", encoding="utf-8")
        def _nonet(*a, **k):
            raise RuntimeError("сеть в тестах запрещена")
        g["fetch_prices"] = lambda ids: {}
        g["fetch_daily"] = lambda sym, days=90: []
        g["_get"] = _nonet
        g["send"] = lambda *a, **k: None
        g["apply_update"] = lambda *a, **k: ("ПОСТАВИЛ БЫ ОБНОВЛЕНИЕ", False)
        g["restart_now"] = lambda *a, **k: None
        P = {"ETH": 2500.0, "UNI": 7.5, "APE": 0.1338, "ONDO": 0.4858, "HPOS": 0.0143, "LINK": 12.85}
        PR = {CG_IDS[k]: v for k, v in P.items()}
        PR["tether"] = 1.0

        def fx():
            cfg = {"coins": [{"symbol": k, "coingecko_id": CG_IDS[k], "levels": []} for k in P],
                   "telegram": {"bot_token": "x", "chat_id": "1"},
                   "holdings": {"USDT": 5000.0, "ETH": 0.6, "APE": 3197.85, "ONDO": 2952.2,
                                "UNI": 0.0, "LINK": 102.8},
                   "targets_usd": {"ETH": 2000, "UNI": 1000, "APE": 1000, "ONDO": 1000,
                                   "HPOS": 1000, "LINK": 1500},
                   "groups": {"APE": "sell"},
                   "ladders": {
                       "UNI": {"invalidate": 4.9, "steps": [
                           {"price": 0, "usd": 500, "done": False},
                           {"price": 8.477, "usd": 250, "done": False},
                           {"price": 6.844, "usd": 250, "done": False}]},
                       "ETH": {"invalidate": 2320, "steps": [
                           {"price": 0, "usd": 1190, "done": False},
                           {"price": 2650, "usd": 595, "done": False},
                           {"price": 2442, "usd": 595, "done": False}]},
                       "APE": {"invalidate": 0.124, "steps": [
                           {"price": 0, "usd": 0, "done": True},
                           {"price": 0.1484, "usd": 264, "done": False},
                           {"price": 0.1314, "usd": 263, "done": False}]}}}
            st = {"trail": {"APE": {"pct": 17.6, "max": 0.160267, "auto": True}},
                  "journal": [{"t": "2026-10-07T12:00", "sym": "UNI", "qty": 63.8,
                               "got_sym": "USDT", "got_qty": 480}]}
            return cfg, st

        def T(name, fn):
            try:
                ok, det = fn()
            except Exception as e:
                ok, det = False, "исключение: " + repr(e)[:120]
            res.append((name, bool(ok), str(det).replace("\n", " ")))

        def t1():
            cfg, st = fx()
            usd = ladder_buy_now(cfg, "UNI", cfg["ladders"]["UNI"], 7.5)[0]
            return usd == 750, "UNI ниже Т1 без покупок: ждали $750, получили $" + str(usd)
        T("v9.2 пропущенный транш «по рынку» добавляется к Т1", t1)

        def t2():
            cfg, st = fx()
            usd, _, _, gap, have, res_ = ladder_buy_now(cfg, "ETH", cfg["ladders"]["ETH"], 2500)
            return usd <= max(0, gap - res_) + 1, "ETH: купить $" + str(round(usd)) + " при gap $" + str(round(gap))
        T("v9.3 покупка не больше, чем не хватает до цели", t2)

        def t3():
            cfg, st = fx()
            _CYCLE.clear(); _CYCLE["ahr"] = 1.5
            a = ladder_buy_now(cfg, "UNI", cfg["ladders"]["UNI"], 9.0)[0]
            b = ladder_buy_now(cfg, "UNI", cfg["ladders"]["UNI"], 8.0)[0]
            _CYCLE.clear()
            return a == 0 and b > 0, "горячий цикл: по рынку $" + str(a) + ", на Т1 $" + str(b)
        T("v9.7 горячий цикл: без входа по рынку, Т1 работает", t3)

        def t4():
            cfg, st = fx()
            cap = {}
            g2 = globals()
            orig = urllib.request.urlopen
            def fake(req, timeout=None):
                cap["u"] = json.loads(req.data.decode())["messages"][0]["content"]
                raise RuntimeError("stop")
            urllib.request.urlopen = fake
            try:
                cfg["anthropic"] = {"api_key": "x"}
                _ask_claude_raw(cfg, "тест", PR, st)
            finally:
                urllib.request.urlopen = orig
            u = cap.get("u", "")
            bad = [x for x in ("ЕЩЁ НЕ ПРОДАНО", "APE -17.6") if x in u]
            ape = [ln for ln in u.split("\n") if ln.startswith("APE: ")]
            if not ape or "НАБОР" not in ape[0]:
                bad.append("APE не помечен как НАБОР: " + (ape[0][:60] if ape else "нет строки"))
            okk = "ЛЕСТНИЦЫ СЕЙЧАС" in u and "АКТУАЛЬНАЯ СТРАТЕГИЯ" in u and not bad
            return okk, ("лишнее в контексте: " + ", ".join(bad)) if bad else "контекст ИИ по плану"
        T("v10.0 ИИ видит план: цели, лестницы, без спящих трейлингов", t4)

        def t5():
            cfg, st = fx()
            badtxt = ("1. APE $428, трейлинг -17.6% от $0.160267 (стоп ≈$0.1321) — близко к триггеру; "
                      "монета в плане на полную продажу, можно не ждать стопа и закрыть по рынку.\n"
                      "2. 1INCH и HPOS — стоит закрыть на ближайшем отскоке.\n"
                      "3. Активных сигналов докупки по лестнице нет.")
            out = ai_guard(cfg, st, PR, badtxt)
            good = ai_guard(cfg, st, PR, "Подрезать ONDO: продать 950 шт (143% цели). APE не продавать.")
            note = [ln for ln in out.split("\n") if "предлагает продать" in ln]
            okk = (bool(note) and "APE" in note[0] and "HPOS" in note[0]
                   and "пора: APE" in out and "Проверка бота" not in good)
            return okk, "плохой текст пойман, нормальный не тронут" if okk else out[-300:]
        T("v10.0 проверка текста ИИ ловит «продать монету из набора»", t5)

        def t6():
            cfg, st = fx()
            apply_portfolio_snapshot(cfg, [{"symbol": "BTC", "qty": 0.234},
                                           {"symbol": "BITCOIN", "qty": 52382.14}])
            hh = cfg["holdings"]
            return "BTC" not in hh and hh.get("HPOS") == 52382.14, "BTC=" + str(hh.get("BTC")) + " HPOS=" + str(hh.get("HPOS"))
        T("v9.4/9.9 скрин: «0.234 BTC» не монета, BITCOIN = HPOS", t6)

        def t7():
            cfg, st = fx()
            ln = [_jline(e) for e in st["journal"]]
            return ln[0].startswith("2026-10-07T12:00 UNI 63.8 шт"), ln[0]
        T("v9.6 журнал с покупками не роняет «Сводку»", t7)

        def t8():
            cfg, st = fx()
            g["_fetch_text"] = lambda url: 'VERSION = "7.9"\nprint(1)\n'
            cfg["update"] = {"url": "https://x", "auto": True, "hours": 6}
            upd_cfg(cfg)["url"] = "https://x"
            r = check_update(cfg, st, force=True) or ""
            return "защита от отката" in r, r[:80]
        T("v9.6 автообновление не откатывает на старую версию", t8)

        def t9():
            cfg, st = fx()
            r = record_trade(cfg, st, "USDT", 480, "UNI", 63.8, src="скрин")
            hh = cfg["holdings"]
            return abs(hh.get("UNI", 0) - 63.8) < 1e-6 and hh["USDT"] < 5000, "UNI " + str(hh.get("UNI")) + ", USDT " + str(hh["USDT"])
        T("v7.8 покупка со скрина записывается как покупка", t9)

        def t10():
            cfg, st = fx()
            iss = health_check(cfg, st, PR)
            okk = any("APE: старая метка" in x for x in iss) and any("HPOS" in x and "нет лестницы" in x for x in iss)
            return okk, "; ".join(iss)[:150]
        T("v10.1 проверка данных видит старые метки и цель без лестницы", t10)

        SEI = ("#SEI\n\nСделка #актуальна\n\n❗ Только спот, никаких фьючей.\nСделка долгосрочная 2-4 мес.\n\n"
               "Сетап: УСТ\n\nТаймФрейм: Месяц :)\n\nТочка Входа: текущие ИЛИ 0.06784\nТочка Входа2: 0.05252\n\n\n"
               "Тейк-Профит: 0.22\n\n\nСтоп: 0.03612")
        TWT = "#TWT\n\nСделка #актуальна✅\n\nСетап: Б+С\n\nТВ: по текущей 0.5\nТВ2: 0.44\n\nТейк: 2.77\n\nСтоп: 0.2457\n\n#дисциплина"
        BNB = ("#BNB хэдж сделка в шорт\n\nЖдем точку входа\nТФ 4ч-1Д\n\nСетап: Слом тренда + FVG\n\n"
               "Точка входа: 748,36\n\nСтоп: 777.91\n\nТейк 1: 703\nТейк 2: 674\nТейк3: 633")

        def t11():
            a, b, c = parse_signal(SEI), parse_signal(TWT), parse_signal(BNB)
            ok = (a and a["sym"] == "SEI" and a["entries"] == [None, 0.05252] and a["takes"] == [0.22]
                  and a["stop"] == 0.03612 and a["side"] == "long" and a["spot_only"]
                  and b and b["entries"] == [None, 0.44] and b["takes"] == [2.77] and b["stop"] == 0.2457
                  and c and c["side"] == "short" and c["entries"] == [748.36] and c["takes"] == [703, 674, 633]
                  and parse_signal("#ZRO Сделка не актуальна +3.15%") is None)
            return ok, str(a)[:90] + " | " + str(c)[:90]
        T("v10.2 разбор сетапов ММ: SEI, TWT, шорт BNB", t11)

        def t12():
            cases = {"#SIREN Не дается. Стоп.": ("stopped", None), "Стоп переносим в БУ": ("be", None),
                     "Переносим стоп на 0.061": ("stop", 0.061), "Фиксируем 50% позиции": ("part", 50),
                     "#ZRO Сделка не актуальна +3.15%": ("close", None), "Отличный день, всем удачи": None}
            bad = [k for k, v in cases.items() if parse_update(k) != v]
            return not bad, "не так: " + "; ".join(k + " → " + str(parse_update(k)) for k in bad)
        T("v10.2 комментарии: стоп, БУ, перенос, частичная фиксация, закрытие", t12)

        def t13():
            sc = {"usd": 100}
            sg = sig_new(sc, parse_signal(SEI), "x:1", "2026-10-12 00:00", 0.07)   # 50$ по рынку
            sig_step(sg, 0.071, 0.0520, 0.055)          # ТВ2 0.05252 исполнен
            two = sum(1 for e in sg["entries"] if e["filled"]) == 2
            sig_apply_update(sg, ("part", 50), 0.10)    # половина по 0.10
            sig_apply_update(sg, ("be", None), 0.10)    # стоп в безубыток
            avg_stop = sg["stop"]
            sig_step(sg, 0.10, avg_stop * 0.99, 0.06)   # выбило в БУ
            ok = two and sg["status"] == "closed" and sg["pnl"] > 0 and 0.055 < avg_stop < 0.07
            sg2 = sig_new(sc, parse_signal(SEI), "x:2", "t", 0.07)
            sig_step(sg2, 0.25, 0.03, 0.2)              # в одной свече и стоп, и тейк → считаем стоп
            ok = ok and sg2["status"] != "open" and sg2["pnl"] < 0
            sg3 = sig_new(sc, parse_signal(TWT), "x:3", "t", 0.30)     # «по текущей 0.5», а цена 0.30
            ok = ok and sg3["entries"][0]["px"] == 0.5 and not sg3["entries"][0]["filled"]
            sg4 = sig_new(sc, parse_signal(TWT), "x:4", "t", 0.52)
            ok = ok and sg4["entries"][0]["filled"] and sg4["status"] == "open"
            return ok, "pnl " + str(sg["pnl"]) + ", БУ " + str(avg_stop) + ", худший случай " + str(sg2["pnl"])
        T("v10.2 тестовый счёт: вход, фиксация, безубыток, стоп раньше тейка, цена ушла от поста", t13)

        def t14():
            cfg, st = fx()
            px = lambda s: (0.07, 0.07, 0.07)
            ls = lambda s: True
            old = [{"src": "1", "mid": 10, "text": TWT, "photo": True, "sender": "A", "reply": 0, "t": "2026-10-14 02:39"}]
            m1 = sig_process(cfg, st, old, px, ls)                      # первый запуск — архив
            new = [{"src": "1", "mid": 20, "text": SEI, "photo": True, "sender": "A", "reply": 0, "t": "2026-10-20 10:00"}]
            m2 = sig_process(cfg, st, old + new, px, ls)
            spam = [{"src": "1", "mid": 21, "text": "#SEI стоп!", "photo": False, "sender": "X", "reply": 20, "t": "t"}]
            m3 = sig_process(cfg, st, old + new + spam, px, ls)       # чужой участник — игнор
            upd = [{"src": "1", "mid": 22, "text": "Переносим стоп на 0.05", "photo": False, "sender": "A", "reply": 20, "t": "t"}]
            m4 = sig_process(cfg, st, old + new + spam + upd, px, ls)
            sg = st["sig"]["book"]["1:20"]
            ok = (not m1 and len(m2) == 1 and "Сигнал ММ" in m2[0] and not m3 and sg["stop"] == 0.05
                  and st["sig"]["book"]["1:10"]["status"] == "archive" and "перенес" in (m4[0] if m4 else ""))
            return ok, "m2=" + str(len(m2)) + " m3=" + str(m3)[:60] + " stop=" + str(sg["stop"])
        T("v10.2 поток канала: архив, новый сигнал, чужие комменты, перенос стопа", t14)

        def t15():
            H = 4 * 3600 * 1000
            t0 = _tms("2026-10-01 00:00")
            def cfn(sym, start):
                if sym == "SEI":     # рынок 0.07 → провал к ТВ2 → рост до тейка 0.22
                    path = [(0.07, 0.072, 0.069, 0.07), (0.07, 0.07, 0.052, 0.055), (0.055, 0.12, 0.055, 0.11),
                            (0.11, 0.23, 0.10, 0.21)]
                elif sym == "TWT":   # вход по 0.5, потом комментарий «стоп в БУ», потом падение
                    path = [(0.5, 0.51, 0.49, 0.5), (0.5, 0.60, 0.5, 0.58), (0.58, 0.58, 0.40, 0.42)]
                else:
                    return []
                return [(t0 + i * H, *x) for i, x in enumerate(path)]
            items = [{"src": "1", "mid": 1, "text": SEI, "photo": True, "sender": "A", "reply": 0, "t": "2026-10-01 00:00"},
                     {"src": "1", "mid": 2, "text": TWT, "photo": True, "sender": "A", "reply": 0, "t": "2026-10-01 00:00"},
                     {"src": "1", "mid": 3, "text": "Стоп в БУ", "photo": False, "sender": "A", "reply": 2, "t": "2026-10-01 08:00"},
                     {"src": "1", "mid": 4, "text": "#ZZZ\nТочка входа: 1\nТейк: 2\nСтоп: 0.5", "photo": True,
                      "sender": "A", "reply": 0, "t": "2026-10-01 00:00"}]
            res = {r["sym"]: r for r in sig_backtest(items, cfn)}
            rep_ = sig_report(list(res.values()), 30)
            ok = (res["SEI"]["status"] == "тейк" and res["SEI"]["pnl"] > 100 and
                  res["TWT"]["status"] == "стоп" and abs(res["TWT"]["pnl"]) < 1 and
                  res["ZZZ"]["status"] == "нет цен" and "Сетапы ММ за 30" in rep_)
            return ok, "SEI " + str(res["SEI"]["status"]) + " " + str(res["SEI"]["pnl"]) + ", TWT " +                 str(res["TWT"]["status"]) + " " + str(res["TWT"]["pnl"])
        T("v10.3 разбор задним числом: тейк, БУ по комментарию, монета без цен", t15)

        def t16():
            # пила вокруг 1.0 ±8% — сетка зарабатывает; падение −40% — сетка не спасает
            saw = [1.0 + 0.08 * math.sin(k / 2.0) for k in range(120)]
            tot, g, tr, hold, ins = grid_sim(saw, 0.9, 1.1, 8)
            dn = [1.0 * (0.996 ** k) for k in range(120)]
            tot2, g2, tr2, hold2, ins2 = grid_sim(dn, 0.9, 1.1, 8)
            ok = g > 20 and tr > 10 and ins > 90 and tot2 < -50 and g2 < 5 and abs(tot2) < abs(hold2) + 1
            return ok, "пила: сетка %.0f$, %d сделок; падение: итог %.0f$ (держать %.0f$)" % (g, tr, tot2, hold2)
        T("v10.4 грид: на пиле зарабатывает, на падении убыток как у монеты", t16)

        def t17():
            D = 86400000
            def mk(f):
                cs, p = [], 1.0
                for k in range(200):
                    o = p
                    p = f(k)
                    cs.append((k * D, o, max(o, p) * 1.01, min(o, p) * 0.99, p))
                return cs
            saw = grid_score(mk(lambda k: 1.0 + 0.12 * math.sin(k / 3.0)))
            trend = grid_score(mk(lambda k: 1.0 * (1.012 ** k)))
            crash = grid_score(mk(lambda k: 1.0 * (0.988 ** k)))
            ok = saw and trend and crash and saw["score"] > trend["score"] and saw["score"] > crash["score"] \
                and saw["cur"] and crash["tot_worst"] < 0
            return ok, "баллы: пила %.1f, рост %.1f, падение %.1f" % (saw["score"], trend["score"], crash["score"])
        T("v10.4 подбор: пила выше тренда и падения, коридор считается", t17)

        def t18():
            cfg = {"holdings": {"USDT": 1000, "APT": 1000.0, "MNT": 1559.0, "UNI": 63.8},
                   "coins": [], "telegram": {}, "cost_cp": False}
            st = {"journal": [
                {"t": "2026-10-08T10:00:00", "sym": "USDT", "qty": 500, "got_sym": "APT", "got_qty": 657.7},
                {"t": "2026-10-09T10:00:00", "sym": "USDT", "qty": 300, "got_sym": "APT", "got_qty": 442.3},
                {"t": "2026-10-10T10:00:00", "sym": "APT", "qty": 100, "got_sym": "USDT", "got_qty": 90},
                {"t": "2026-09-01T10:00:00", "sym": "USDT", "qty": 999, "got_sym": "MNT", "got_qty": 500}]}
            cfg["ledger_adj"] = [{"t": "2026-10-11T10:00:00", "sym": "UNI", "dq": 63.8, "px": 7.5, "why": "скрин"}]
            b = cost_book(cfg, st, {"APT": 0.70, "MNT": 0.58, "UNI": 9.0}, "2026-09-21")
            apt, mnt, uni = b["APT"], b["MNT"], b["UNI"]
            avg_apt = 800 / 1100.0
            ok = (abs(apt["avg"] - avg_apt) < 1e-6 and apt["base_q"] == 0 and not apt["est"]
                  and abs(apt["realized"] - (90 - avg_apt * 100)) < 0.01
                  and abs(mnt["avg"] - 0.58) < 1e-9 and mnt["est"]          # куплено до старта — по цене старта
                  and abs(uni["avg"] - 7.5) < 1e-9 and uni["base_q"] == 0)   # пришло скрином — по цене того дня
            cfg["cost_manual"] = {"MNT": 1.10}
            ok = ok and abs(cost_book(cfg, st, {"APT": 0.7, "MNT": 0.58}, "2026-09-21")["MNT"]["avg"] - 1.10) < 1e-9
            return ok, "APT %.4f (реализ. %.2f), MNT %.3f, UNI %.2f" % (apt["avg"], apt["realized"], mnt["avg"], uni["avg"])
        T("v10.5 цена покупки: журнал, продажа, до старта, пополнение скрином, ручная", t18)

        def t19():
            h = dict(COST_CP[2][1])
            h["USDT"] = 8625
            cfg = {"holdings": h, "coins": [], "telegram": {}}
            st = {"journal": [
                {"t": "2026-10-01T10:00:00", "sym": "USDT", "qty": 410, "got_sym": "PEPE", "got_qty": 100000000},
                {"t": "2026-10-08T10:00:00", "sym": "USDT", "qty": 500, "got_sym": "APT", "got_qty": 657.72668},
                {"t": "2026-10-09T10:00:00", "sym": "USDT", "qty": 500, "got_sym": "TWT", "got_qty": 917.5663}]}
            W = _cp_windows("2026-10-19T10:00")
            wp = {"MNT": {W[0]: 0.60, W[1]: 0.56}, "PEPE": {W[0]: 4.0e-06}, "HPOS": {W[1]: 0.0153},
                  "UNI": {W[1]: 7.5}, "AAVE": {W[0]: 170.0}}
            bp = {"PEPE": 4.5e-06, "ETH": 2775.0, "APT": 0.79}
            b = cost_book(cfg, st, bp, "2026-09-21", wp, "2026-10-19T10:00")
            apt, pepe, mnt, hp, aave = b["APT"], b["PEPE"], b["MNT"], b["HPOS"], b["AAVE"]
            pepe_cost = 55820110.218 * 4.5e-06 + 410 + (221787182.9 - 55820110.218 - 100000000) * 4.0e-06
            mnt_cost = 1557.404137 * 0.60 + (1559.0149 - 1557.404137) * 0.56
            ok = (abs(apt["avg"] - 500 / 657.72668) < 1e-9 and not apt["est"]
                  and abs(mnt["cost"] - mnt_cost) < 0.01 and mnt["est"]
                  and abs(hp["avg"] - 0.0153) < 1e-9 and abs(aave["avg"] - 170.0) < 1e-6
                  and abs(pepe["cost"] - pepe_cost * 221692674.2 / 221787182.9) < 0.5)
            return ok, "APT %.4f MNT %.4f HPOS %.4f AAVE %.1f PEPE %.3g" % (apt["avg"], mnt["avg"], hp["avg"], aave["avg"], pepe["avg"])
        T("v10.6 сверки кошелька: покупки без скрина — по средней цене промежутка", t19)

        def t20():
            sv = {k: g[k] for k in ("pf_value", "fetch_market", "cost_book", "_delta")}
            try:
                rows = [("USDT", 8625.0, 1.0, 8625.0), ("ETH", 0.587, 2423.8, 1423.0),
                        ("PEPE", 2.2e8, 4.06e-06, 900.0), ("HPOS", 52382.0, 0.01395, 731.0),
                        ("DUST", 1.0, 0.1, 0.1)]
                g["pf_value"] = lambda c, p: (11679.0, rows)
                g["fetch_market"] = lambda c, s: {CG_IDS["ETH"]: {"c24": 0.6}}
                g["cost_book"] = lambda *a, **k: {"ETH": {"avg": 2736.0},
                                                  "PEPE": {"avg": 4.482e-06, "est": 1},
                                                  "HPOS": {"avg": 0.0143}}
                g["_delta"] = lambda st, t, h: (None, None)
                txt = cmd_portfolio_tbl({"targets_usd": {"ETH": 2000, "PEPE": 1000}}, {}, {})
            finally:
                g.update(sv)
            import html as _h
            pre = _h.unescape(txt.split("<pre>")[1].split("</pre>")[0]).split("\n")
            w = max(len(x) for x in pre)
            eth = [x for x in pre if x.startswith("ETH")]
            pepe = [x for x in pre if x.startswith("PEPE")]
            ok = (w <= 32 and "DUST" not in txt and "вход $2736" in txt.split("<pre>")[0]
                  and eth and "2736" in eth[0] and "2424" in eth[0] and eth[0].endswith("-11.4 ")
                  and pepe and "4.5e-6" in pepe[0] and "4.1e-6" in pepe[0] and pepe[0].endswith("-9.4*")
                  and not any(x.startswith("USDT") for x in pre)
                  and len({len(x) for x in pre}) == 1 and "Вложено в монеты $" in txt)
            return ok, "ширина %d; %s" % (w, eth[0].strip() if eth else "нет ETH")
        T("v10.8 /portfolio: список + сводка (покупка/текущая/P&L), ширина под телефон", t20)

        def t21():
            P2 = {"ETH": 2424.0, "PEPE": 4.06e-06, "HPOS": 0.01395, "ARB": 0.193, "UNI": 7.37, "APE": 0.1417,
                  "1INCH": 0.093, "LTC": 59.49, "LINK": 12.12, "ONDO": 0.435, "AAVE": 152.6, "MNT": 0.528,
                  "TWT": 0.448, "APT": 0.7685, "HYPE": 82.0, "SOL": 106.0, "LDO": 0.41, "SUI": 1.04,
                  "TAO": 300.0, "STRK": 0.12, "PLUME": 0.05, "ENA": 0.3}
            PR2 = {CG_IDS[k]: v for k, v in P2.items()}
            PR2["tether"] = 1.0
            H = {"USDT": 8625.0, "ETH": 0.5871687, "PEPE": 221692674.2, "HPOS": 52382.14, "ARB": 3766.68,
                 "UNI": 63.847, "APE": 3197.85, "1INCH": 4780.51, "LTC": 7.0875, "LINK": 102.8, "ONDO": 2952.2,
                 "AAVE": 4.744, "MNT": 1559.0, "TWT": 917.66, "APT": 657.73}
            cfg = {"coins": [{"symbol": k, "coingecko_id": CG_IDS[k], "levels": []} for k in P2
                             if k not in ("SOL", "LDO", "SUI")],
                   "holdings": dict(H), "targets_usd": dict(TARGETS_USD), "ladders": {},
                   "telegram": {"bot_token": "x", "chat_id": "1"}}
            for k in ("ETH", "ARB", "ENA"):
                set_target(cfg, {}, PR2, k, TARGETS_USD.get(k, 1000))
            st = {"migrated_106": True}
            sv = {k: g[k] for k in ("fetch_market", "_delta")}
            g["fetch_market"] = lambda c, s_: {}
            g["_delta"] = lambda st_, t_, h_: (None, None)
            try:
                msg = migrate_109(cfg, st, PR2)
            finally:
                g.update(sv)
            tg = cfg["targets_usd"]
            lad = cfg["ladders"]
            e_buy = ladder_buy_now(cfg, "ETH", lad["ETH"], 1500.0)[0]       # ETH −38%: держим, не покупаем
            hype = lad.get("HYPE", {}).get("steps", [])
            strk = lad.get("STRK", {}).get("steps", [])
            need, res, usdt = sleeve_cash(cfg, PR2)
            need_drop = sleeve_cash(cfg, dict(PR2, **{CG_IDS["ETH"]: 1500.0}))[0]   # падение «держим» не тянет деньги
            st2 = {}
            a1 = check_mm_tp(cfg, st2, dict(PR2, **{CG_IDS["LINK"]: 44.0}))
            a2 = check_mm_tp(cfg, st2, dict(PR2, **{CG_IDS["LINK"]: 45.0}))
            fake = "x/*PUBLIC_START*/" + json.dumps({"updated": "2026-11-01", "name": "T", "coins": [
                {"t": k, "qty": 10, "invested": 100, "levels": [[5, 10]]} for k in ("HYPE", "SOL", "XRP")]}) + \
                "/*PUBLIC_END*/;"
            ref = parse_mm_html(fake.encode())
            bad = False
            try:
                parse_mm_html(b"<html>nothing</html>")
            except ValueError:
                bad = True
            sv = {k: g[k] for k in ("fetch_market", "_delta")}
            try:
                g["fetch_market"] = lambda c, s_: {}
                g["_delta"] = lambda st_, t_, h_: (None, None)
                pf = cmd_portfolio_tbl(cfg, st, PR2)
                mmt = cmd_mm(cfg, st, PR2)
            finally:
                g.update(sv)
            ok = (msg and st.get("migrated_109") and "ENA" not in tg and "ENA" not in lad
                  and all(cfg["sleeves"].get(k) == "mm" for k in MM_SYMS)
                  and cfg["sleeves"].get("TAO") == "own" and is_hold(cfg, "ETH") and not is_hold(cfg, "UNI")
                  and e_buy == 0 and all(tg[k] == 1000 for k in MM_SYMS)
                  and tg["STRK"] == 500 and tg["PLUME"] == 500 and tg["TAO"] == 1000
                  and abs(tg["ETH"] - 1423) <= 1 and lad["ETH"].get("paused")
                  and len(hype) == 3 and hype[0]["usd"] == 500 and len(strk) == 3
                  and 5300 < need["mm"] < 5700 and 2300 < need["own"] < 2700 and abs(need_drop["own"] - need["own"]) < 1 and abs(res - (usdt - need["mm"] - need["own"])) < 1
                  and len(a1) == 1 and "ММ продаёт 5%" in a1[0] and a2 == []
                  and set(ref["coins"]) == {"HYPE", "SOL", "XRP"} and bad
                  and len(msg) < 3800 and "Часть ММ — $" in pf and "Algrtm — $" in pf and "-- Algrtm " in pf and "-- ММ " in pf and "держим" in pf
                  and "Ещё не купили: HYPE, SOL, LDO, SUI" in mmt)
            return ok, "ММ нужно $%d, своя $%d, резерв $%d; HYPE шаги %s" % (
                need["mm"], need["own"], res, [x["usd"] for x in hype])
        T("v10.9 две части: ММ $1000×10, своя (держим/набор), уровни ММ, трекер .html", t21)

        def t22():
            sent = []
            old_tg = g["tg"]
            g["tg"] = lambda tok, meth, **kw: sent.append(kw.get("text", "")) or {"ok": True, "result": {"message_id": 1}}
            try:
                body = "\n".join("строка %03d " % i + "x" * 30 for i in range(85))
                keep["send"]({"telegram": {"bot_token": "x", "chat_id": "1"}},
                             body + "\n<pre>" + "\n".join("ряд %02d" % i + "." * 24 for i in range(20)) + "</pre>\nконец")
            finally:
                g["tg"] = old_tg
            ok = len(sent) >= 2 and all(c.count("<pre>") == c.count("</pre>") for c in sent) \
                and all(len(c) <= 3800 for c in sent) and "конец" in sent[-1]
            return ok, "кусков %d, длины %s" % (len(sent), [len(c) for c in sent])
        T("v10.9 длинное сообщение не режет таблицу <pre> пополам", t22)

        def t23():
            tpl = ("<html><head><title>Трекер фиксации</title></head><body><script>"
                   "var LS_MY='fix-my-v2', LS_ADMIN='x'; var PUBLIC=/*PUBLIC_START*/{}/*PUBLIC_END*/;"
                   "var states={nikita:1,my:readLS(LS_MY)||{name:'Мой портфель',ui:Object.assign({},UI_DEF),coins:[]}};"
                   " var mode='nikita',state=states.nikita; route();</script></body></html>")
            cfg = {"holdings": {"LINK": 102.8, "AAVE": 4.744, "ETH": 0.587, "HYPE": 0, "USDT": 100},
                   "sleeves": {"LINK": "mm", "AAVE": "mm", "HYPE": "mm", "ETH": "own"},
                   "cost_manual": {"LINK": 13.59, "ETH": 2736}, "coins": [], "telegram": {"bot_token": "x", "chat_id": "1"}}
            PR3 = {CG_IDS["LINK"]: 12.12, CG_IDS["AAVE"]: 152.6, CG_IDS["ETH"]: 2424.0, "tether": 1.0}
            st = {}
            _fm = g["fetch_market"]
            g["fetch_market"] = lambda c, s_: {CG_IDS["LINK"]: {"c24": 1.5}}
            try:
                data, err = build_tracker(cfg, st, PR3, "mm", tpl=tpl)
            finally:
                g["fetch_market"] = _fm
            html = (data or b"").decode()
            m_ = re.search(r"\|\|(\{\"name\".*?),\"ui\":Object\.assign", html)
            my = json.loads(m_.group(1) + "}") if m_ else {}
            link = [c for c in my.get("coins", []) if c["t"] == "LINK"]
            bad, err2 = build_tracker(cfg, st, PR3, "mm", tpl=tpl.replace("coins:[]}}", "coins:[],x:1}}"))
            calls = []
            g["tg_send_document"] = lambda c, n, d, cap="": calls.append(n) or True
            g["TRACKER_FILE"].write_text(tpl, encoding="utf-8")
            r1 = tracker_tick(cfg, st, PR3, 1000.0)
            r2 = tracker_tick(cfg, st, PR3, 1300.0)
            r3 = tracker_tick(cfg, st, PR3, 1700.0)
            r4 = tracker_tick(cfg, st, PR3, 9999.0) or tracker_tick(cfg, st, PR3, 20000.0)   # без изменений — не шлём повторно
            cfg["holdings"]["LINK"] = 110.0
            r5 = tracker_tick(cfg, st, PR3, 20100.0)
            ok = (not err and "LS_MY='ois-mm-" in html and "fix-my-v2" not in html and "#my" in html
                  and "<title>OIS Трекер · ММ</title>" in html and "ois-mm-')===0" in html
                  and my.get("name") == "OIS Трекер · ММ" and {c["t"] for c in my["coins"]} == {"LINK", "AAVE"}
                  and link and abs(link[0]["invested"] - 102.8 * 13.59) < 0.05 and link[0]["qty"] > 0
                  and (link[0].get("last") or {}).get("p") == 12.12 and link[0]["last"].get("ch") == 1.5
                  and len(link[0]["levels"]) == len(mm_ref(cfg)["coins"]["LINK"]["levels"]) > 0
                  and all(l.get("id") for l in link[0]["levels"])
                  and bad is None and "изменился" in err2
                  and (r1, r2, r3, r4, r5) == (False, False, True, False, False)
                  and calls == ["tracker-mm.html", "tracker-algrtm.html"])
            return ok, "монет %d, LINK вложено %s, отправки %s" % (
                len(my.get("coins", [])), link[0]["invested"] if link else "?", calls)
        T("v10.11 наш трекер: данные во «Мой портфель», уровни ММ, пересылка после изменений", t23)

        def t24():
            tpl = ("<html><head><title>Трекер фиксации</title></head><body><script>"
                   "var LS_MY='fix-my-v2'; var states={nikita:1,my:readLS(LS_MY)||{name:'Мой портфель',"
                   "ui:Object.assign({},UI_DEF),coins:[]}}; var mode='nikita',state=states.nikita;</script></body></html>")
            g["TRACKER_FILE"].write_text(tpl, encoding="utf-8")
            cfg = {"holdings": {"LINK": 102.8, "ETH": 0.587}, "sleeves": {"LINK": "mm", "ETH": "own"},
                   "cost_manual": {"LINK": 13.59, "ETH": 2736}, "coins": [], "telegram": {"bot_token": "x", "chat_id": "1"}}
            PR4 = {CG_IDS["LINK"]: 12.12, CG_IDS["ETH"]: 2424.0}
            got = []
            g["tg_send_document"] = lambda c, n, d, cap="": got.append((n, cap, d)) or True
            r = cmd_tracker(cfg, {}, PR4, ["name", "Мой", "Крипто"])
            caps = [x[1] for x in got]
            html = got[1][2].decode() if len(got) > 1 else ""
            ok = (r is None and [x[0] for x in got] == ["tracker-mm.html", "tracker-algrtm.html"]
                  and cfg.get("tracker_name") == "Мой Крипто" and "Мой Крипто · ММ" in caps[0]
                  and "<title>Мой Крипто · Algrtm</title>" in html
                  and BTN.get("Трекер") == "/tracker" and "Трекер" in KEYBOARD)
            return ok, "файлы %s" % [x[0] for x in got]
        T("v10.13 кнопка «Трекер»: свежие страницы и своё название", t24)

        def t25():
            L = [_sig_lev("#ETH лонг\nПлечо: 5x"), _sig_lev("Плечо х10"), _sig_lev("Leverage 20"),
                 _sig_lev("#SOL\nx15\nСтоп: 1"), _sig_lev("Тейк 1: 2x рост"), _sig_lev("нет плеча тут 3"),
                 _sig_lev("#UNI\nСделка #актуальна\nТФ 1Д\nСпот/фьючерсы x9\n\nСетап: FVG, OTE"),
                 _sig_lev("Фьючерсы 12х"), _sig_lev("Только спот, фьючерсы без плеча")]
            post = ("#ABC лонг\nПлечо: 20x\nТочка входа: 10\nТейк 1: 12\nСтоп: 9.4")
            items = [{"src": "x", "mid": 1, "t": "2026-10-01 00:00", "text": post, "photo": True, "sender": 7}]
            t0 = _tms("2026-10-01 00:00")
            cs = [(t0, 10.5, 10.6, 9.95, 10.2), (t0 + 14400000, 10.2, 12.5, 10.1, 12.3)]
            res = sig_backtest(items, lambda sym, st: cs, 100.0)
            r = res[0] if res else {}
            blk = sig_lev_block([{"t": "1", "sym": "AAA", "R": 1.0, "stop_pct": 0.06, "lev": 20},
                                 {"t": "2", "sym": "BBB", "R": -1.0, "stop_pct": 0.05, "lev": 5},
                                 {"t": "3", "sym": "CCC", "R": -1.0, "stop_pct": 0.05, "lev": None},
                                 {"t": "4", "sym": "DDD", "R": 2.0, "stop_pct": 0.04, "lev": None}], 500.0, 10.0)
            txt = "\n".join(blk)
            ok = (L == [5, 10, 20, 15, None, 1, 9, 12, 1] and r.get("lev") == 20 and abs((r.get("stop_pct") or 0) - 0.06) < 1e-9
                  and r.get("R") and 3.2 < r["R"] < 3.35 and r.get("status") == "тейк"
                  and "+1.0R = <b>+10$</b>" in txt and "Худшая серия: 2" in txt and "просадка -20$" in txt
                  and "ликвидация раньше стопа была бы в 1 сделк. (#AAA)" in txt)
            return ok, "плечи %s, R=%s, %s" % (L, r.get("R"), r.get("status"))
        T("v10.15 сигналы с плечом: чтение плеча, R на сделку, серия, просадка, ликвидация до стопа", t25)

        def t26():
            t0 = _tms("2026-10-01 00:00")
            items = [{"src": "x", "mid": 1, "t": "2026-10-01 00:00", "photo": True, "sender": 7,
                      "text": "#AAA лонг\nСпот/фьючерсы x9\nТочка входа: 10\nТейк 1: 12\nТейк 2: 14\nСтоп: 9"},
                     {"src": "x", "mid": 2, "t": "2026-10-01 00:00", "photo": True, "sender": 7,
                      "text": "#BBB шорт\nТочка входа: 50\nТейк: 40\nСтоп: 55"}]
            cs = {"AAA": [(t0, 10.2, 10.3, 9.9, 10.1), (t0 + 14400000, 10.1, 11.2, 10.0, 11.0)],
                  "BBB": [(t0, 45.0, 46.0, 44.0, 45.5)]}
            res = sig_backtest(items, lambda sym, st: cs[sym], 100.0)
            txt = sig_open_report(res, lambda sym: {"AAA": 11.0, "BBB": 46.0}[sym], "2026-10-02T10:00:00")
            ok = ("<b>#AAA</b> лонг" in txt and "в посте x9" in txt and "вход 10 → сейчас 11 (+10.0%, +1.0R)" in txt
                  and "стоп 9 (-18.2%)" in txt and "тейки 12 (+9.1%), 14 (+27.3%)" in txt
                  and "<b>#BBB</b> шорт" in txt and "ждёт входа: 50 (+8.7%)" in txt and "стоп 55 (+19.6%)" in txt
                  and json.dumps(res))
            return ok, txt.split("\n")[2] if txt.count("\n") > 2 else txt
        T("v10.17 /signals open: вход, стоп, тейки и расстояния от цены", t26)

        def t27():
            calls = []
            sv = g["cmd_sig_history"]
            fake = [{"sym": "AAA", "side": "long", "t": "2026-10-01 00:00", "status": "открыта", "entry": 10.0,
                     "stop0": 9.0, "stop_now": 9.0, "takes": [12.0], "takes_done": 0, "last": 11.0, "lev": None}]

            def _hist(cfg_, st_, d):
                calls.append(d)
                st_.setdefault("sig", {})["history"] = {"t": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                                        "days": d, "res": fake}
                return "ok"
            g["cmd_sig_history"] = _hist
            sv_px = g["_sig_px_now"]
            g["_sig_px_now"] = lambda sym: 11.0
            try:
                st = {"sig": {"history": {"t": "2026-10-01T00:00:00+00:00", "res": []}}}
                cfg = {"telegram": {"bot_token": "x", "chat_id": "1"}, "signals": {}}
                a1 = handle(cfg, st, {}, "\U0001F3E6 Биржа")
                a2 = handle(cfg, st, {}, "\U0001F3E6 Биржа")      # свежий разбор — повторно канал не читаю
            finally:
                g["cmd_sig_history"] = sv
                g["_sig_px_now"] = sv_px
            ok = (calls == [45] and "#AAA" in (a1 or "") and "#AAA" in (a2 or "") and BTN.get("Биржа") == "/signals open"
                  and "Биржа" in KEYBOARD)
            return ok, "обновлений разбора: %d" % len(calls)
        T("v10.18 кнопка «Биржа»: открытые сделки, сама обновляет устаревший разбор", t27)

        def t28():
            sv = g["bx_signed"]

            def fake(cfg_, path, params=None):
                if "swap" in path and "balance" in path:
                    return {"code": 0, "data": {"balance": {"asset": "USDT", "balance": "500.12",
                                                            "availableMargin": "480", "unrealizedProfit": "-1.25"}}}
                if "positions" in path:
                    return {"code": 0, "data": [{"symbol": "UNI-USDT", "positionSide": "SHORT", "positionAmt": "-13",
                                                 "avgPrice": "7.48", "leverage": 7, "liquidationPrice": "8.5",
                                                 "unrealizedProfit": "2.3"},
                                                {"symbol": "X-USDT", "positionAmt": "0"}]}
                return {"code": 100001, "msg": "x"}
            g["bx_signed"] = fake
            try:
                txt = bx_futures_text({"bingx": {"key": "k", "secret": "s"}})
                none = bx_futures_text({})
            finally:
                g["bx_signed"] = sv
            ok = ("Баланс 500.1 USDT" in txt and "UNI-USDT шорт x7" in txt and "ликв. 8.5" in txt
                  and "X-USDT" not in txt and none == "")
            return ok, txt.replace("\n", " / ")[:120]
        T("v10.18 BingX фьючерсы: баланс и позиции (только чтение)", t28)

        def t29():
            P5 = {"ETH": 2424.0, "PLUME": 0.017, "LTC": 59.5}
            PR5 = {CG_IDS[k]: v for k, v in P5.items()}
            cfg = {"holdings": {"ETH": 0.587, "LTC": 7.08}, "coins": [], "telegram": {},
                   "targets_usd": {"ETH": 1431, "PLUME": 500, "LTC": 426}, "hold": ["ETH", "LTC"],
                   "sleeves": {"ETH": "own", "PLUME": "own", "LTC": "own"},
                   "ladders": {"ETH": {"invalidate": 2100, "paused": True, "steps": [
                                   {"price": 0, "usd": 466, "done": False}]},
                               "LTC": {"invalidate": 50, "paused": True, "steps": [{"price": 0, "usd": 500, "done": False}]},
                               "PLUME": {"invalidate": 0.01548, "steps": []}}}
            set_target(cfg, {}, PR5, "PLUME", 500)               # старый слом 0.01548 выше новых уровней
            lad = cfg["ladders"]["PLUME"]
            lo = min(float(x["price"]) for x in lad["steps"] if x.get("price"))
            iss = health_check(cfg, {}, PR5)
            cfg["ladders"]["PLUME"]["invalidate"] = lo            # сломанная лестница из прошлой версии
            st = {"migrated_109": True}
            msg = migrate_119(cfg, st, PR5)
            ok = (float(lad["invalidate"]) < lo and not any(x.startswith(("ETH", "LTC")) for x in iss)
                  and not any("PLUME" in x for x in iss)
                  and msg and "PLUME" in msg and float(cfg["ladders"]["PLUME"]["invalidate"]) < lo)
            return ok, "PLUME Т2 %s, слом %s; проверка: %s" % (lo, cfg["ladders"]["PLUME"]["invalidate"], iss)
        T("v10.19 проверка не ругается на «держим»; слом всегда ниже Т2", t29)

        def t30():
            a = parse_signal("#ETH лонг\nТочка входа: 2 500\nТейк: 3 000\nСтоп: 2 380")
            b = parse_signal("#UNI\nТочка входа: 7,481\nТейк-профит: 10,93\nСтоп-лосс: 6,7")
            c = parse_signal("#BTC\nТочка входа: 108 500.5\nТейк: 120000\nСтоп: 101 000")
            res = [{"sym": "ETH", "side": "long", "t": "2026-09-29 00:00", "status": "открыта", "entry": 2500.0,
                    "stop0": 2.0, "stop_now": 2.0, "takes": [3000.0], "takes_done": 0, "last": 2381.0}]
            txt = sig_open_report(res, lambda s_: 2381.0)
            ok = (a and a["entries"] == [2500.0] and a["stop"] == 2380.0 and a["takes"] == [3000.0]
                  and b and b["entries"] == [7.481] and b["stop"] == 6.7
                  and c and c["entries"] == [108500.5] and c["stop"] == 101000.0
                  and "стоп похоже прочитан неверно" in txt)
            return ok, "ETH %s / UNI %s / BTC %s" % (a and a["stop"], b and b["stop"], c and c["stop"])
        T("v10.20 числа с пробелами («2 380»), подсветка подозрительного стопа", t30)
    finally:
        for k, v in keep.items():
            g[k] = v
        _CYCLE.clear(); _CYCLE.update(keep_cycle)
        try:
            import shutil as _shx
            _shx.rmtree(tmp, ignore_errors=True)
        except Exception:
            pass
    return res


def cmd_tests():
    r = run_regression()
    ok = sum(1 for x in r if x[1])
    out = ["\U0001F9EA <b>ТЕСТЫ ЛОГИКИ</b>: " + str(ok) + " из " + str(len(r))]
    for name, good, det in r:
        out.append(("\u2705 " if good else "\u274C ") + name + ("" if good else "\n   " + det))
    return "\n".join(out)


# ---------- v10.2: сделки из канала ММ — тестовый счёт ----------
import hmac as _hmac
import hashlib as _hl2

SIG_FEE = 0.001          # 0.1% за сделку (BingX спот)
SIG_NUM = r"([0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3})+(?:[.,][0-9]+)?(?![0-9])|[0-9]+(?:[.,][0-9]+)?)"   # «2 380» = 2380


def _fnum(s):
    try:
        return float(re.sub(r"[ \u00a0\u202f]", "", str(s)).replace(",", "."))
    except Exception:
        return None


def _sig_ticker(text):
    m = re.search(r"#([A-Z][A-Z0-9]{1,14})(?![A-Za-z0-9])", text or "")
    return m.group(1) if m else None


def parse_signal(text):
    """Пост-сетап → dict или None. Только по формату, без ИИ."""
    t = text or ""
    sym = _sig_ticker(t)
    if not sym:
        return None
    stop = re.search(r"Стоп(?:[-\s]*лосс)?\s*[:：]\s*" + SIG_NUM, t, re.I)
    takes = [_fnum(x) for x in re.findall(
        r"Тейк(?:[-\s]*[Пп]рофит)?\s*\d*\s*[:：]\s*" + SIG_NUM, t, re.I)]
    entries, market, mref = [], False, None
    for line in t.split("\n"):
        mm = re.match(r"\s*(?:Точка\s*[Вв]хода|ТВ)\s*\d*\s*[:：]?\s*(.*)$", line, re.I)
        if not mm or not re.match(r"\s*(?:Точка\s*[Вв]хода|ТВ)", line, re.I):
            continue
        val = mm.group(1)
        if re.search(r"текущ|рын|market", val, re.I):
            market = True
            entries.append(None)
            n = re.search(SIG_NUM, val)
            if n and mref is None:
                mref = _fnum(n.group(1))
            continue
        n = re.search(SIG_NUM, val)
        if n:
            entries.append(_fnum(n.group(1)))
    if not stop or not takes or not entries:
        return None
    short = bool(re.search(r"шорт|short", t, re.I))
    return {"sym": sym, "side": "short" if short else "long", "lev": _sig_lev(t),
            "entries": entries, "market": market, "mref": mref, "stop": _fnum(stop.group(1)),
            "takes": [x for x in takes if x],
            "spot_only": bool(re.search(r"только\s*спот", t, re.I)),
            "closed": bool(re.search(r"не\s*актуальн", t, re.I))}


def _sig_lev(t):
    """Плечо из поста: «Плечо: 5x», «плечо х10», «Leverage 20», отдельная строка «x10» / «10х»."""
    for line in (t or "").split("\n"):
        if re.search(r"(без|нет)\s+плеч", line, re.I):
            return 1
        if re.search(r"фьюч|futures|perp", line, re.I):        # «Спот/фьючерсы x9» (формат ММ)
            m = re.search(r"(?<![A-Za-zА-Яа-я0-9])(?:[xхXХ]\s?(\d{1,3})|(\d{1,3})\s?[xхXХ])(?![A-Za-zА-Яа-я0-9])", line)
            if m:
                v = int(m.group(1) or m.group(2))
                return v if 1 <= v <= 125 else None
        if re.search(r"плеч|leverage|кредитн", line, re.I):
            m = re.search(r"(\d{1,3})\s*[xхXХ]|[xхXХ]\s*(\d{1,3})|(\d{1,3})", line)
            if m:
                v = int(next(g for g in m.groups() if g))
                return v if 1 <= v <= 125 else None
        m = re.match(r"\s*(?:[xхXХ]\s*(\d{1,3})|(\d{1,3})\s*[xхXХ])\s*$", line)
        if m:
            v = int(m.group(1) or m.group(2))
            return v if 1 <= v <= 125 else None
    return None


def parse_update(text):
    """Комментарий к сделке → (действие, значение) или None."""
    t = (text or "").lower()
    if re.search(r"(в\s*бу\b|в\s*б/у|безубыт)", t):
        return ("be", None)
    m = re.search(r"(перенос|переставл|двига|подтяг|сдвига)\w*[^0-9\n]{0,40}?" + SIG_NUM, t)
    if m and "стоп" in t:
        return ("stop", _fnum(m.group(2)))
    m = re.search(r"стоп\s*[:：]\s*" + SIG_NUM, t)
    if m:
        return ("stop", _fnum(m.group(1)))
    m = re.search(r"(фикс\w*|закрыва\w*|закрыл\w*|скида\w*|сним\w*|продаем|продаём)"
                  r"[^.\n]{0,30}?(\d{1,3})\s*%", t)
    if m and 0 < int(m.group(2)) < 100:
        return ("part", int(m.group(2)))
    if re.search(r"(не\s*да[её]тся|выбило|по\s*стопу|стоп\s*[.!]|^\s*стоп\s*$|словили\s*стоп)", t, re.M):
        return ("stopped", None)
    if re.search(r"(не\s*актуальн|закрыва\w*\s*(полностью|всю|позици|сделк)|фиксируем\s*(всё|все|полностью))", t):
        return ("close", None)
    return None


def _sig_cfg(cfg):
    return cfg.setdefault("signals", {"on": True, "usd": 100, "max_open": 5,
                                      "mode": "paper"})


def _sig_srcs(cfg):
    srcs = cfg.get("tg_reader", {}).get("sources") or []
    want = _sig_cfg(cfg).get("src")
    if want:
        return [s for s in srcs if str(s.get("id")) == str(want)]
    mm = [s for s in srcs if "ММ" in s.get("title", "") and "НОВОСТ" not in s.get("title", "").upper()]
    return mm or srcs[:1]


def sig_fetch(cfg, state, limit=60, since_days=None):
    """Последние посты канала ММ (с правками) — для сигналов."""
    srcs = _sig_srcs(cfg)
    if not srcs:
        return []
    cl = _client(cfg)
    if cl is None:
        return []

    async def go():
        await cl.connect()
        out = []
        try:
            if not await cl.is_user_authorized():
                return []
            for s in srcs:
                try:
                    ent = await cl.get_entity(int(s["id"]))
                    edge = (datetime.now(timezone.utc) - timedelta(days=since_days)) if since_days else None
                    async for m in cl.iter_messages(ent, limit=limit):
                        if edge and m.date < edge:
                            break
                        txt = m.message or ""
                        if not txt:
                            continue
                        rt = getattr(m, "reply_to", None)
                        out.append({"src": str(s["id"]), "mid": int(m.id), "text": txt[:2500],
                                    "photo": bool(getattr(m, "photo", None)),
                                    "sender": str(getattr(m, "sender_id", "") or ""),
                                    "reply": int(getattr(rt, "reply_to_msg_id", 0) or 0) if rt else 0,
                                    "t": m.date.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M")})
                except Exception as e:
                    print("[sig] fetch", s.get("id"), e, flush=True)
        finally:
            await cl.disconnect()
        return out
    try:
        return sorted(_run(go()), key=lambda x: (x["src"], x["mid"]))
    except Exception as e:
        print("[sig] fetch", e, flush=True)
        return []


def sig_price(sym, since_ms=0):
    """(high, low, last) с момента since_ms: свечи Crypto.com 15м, иначе тикер BingX."""
    try:
        q = urllib.parse.urlencode({"instrument_name": sym + "_USD", "timeframe": "15m", "count": 300})
        rows = _get(CDC_CANDLES + "?" + q).get("result", {}).get("data", [])
        rows = [r for r in rows if int(r["t"]) >= since_ms] or rows[-1:]
        if rows:
            return (max(float(r["h"]) for r in rows), min(float(r["l"]) for r in rows),
                    float(sorted(rows, key=lambda r: int(r["t"]))[-1]["c"]))
    except Exception as e:
        print("[sig] cdc", sym, e, flush=True)
    try:
        d = _get(BX_URL + "/openApi/spot/v1/ticker/24hr?symbol=" + sym + "-USDT")
        rows = d.get("data") or []
        r = rows[0] if isinstance(rows, list) and rows else rows
        last = float(r.get("lastPrice"))
        return (last, last, last)
    except Exception as e:
        print("[sig] bingx", sym, e, flush=True)
    return None


def bx_listed(sym):
    try:
        d = _get(BX_URL + "/openApi/spot/v1/ticker/24hr?symbol=" + sym + "-USDT")
        return bool(d.get("data")) and int(d.get("code", 0) or 0) == 0
    except Exception:
        return None


# --- движок тестового счёта ---
def _sig_sell(sg, qty, px, why):
    qty = min(qty, sg["qty"])
    if qty <= 0:
        return 0.0
    avg = sg["cost"] / sg["qty"] if sg["qty"] else px
    if sg["side"] == "long":
        pnl = qty * px * (1 - SIG_FEE) - qty * avg
    else:
        pnl = qty * avg - qty * px * (1 + SIG_FEE)
    sg["qty"] -= qty
    sg["cost"] -= qty * avg
    sg["pnl"] = round(sg.get("pnl", 0.0) + pnl, 2)
    sg.setdefault("log", []).append(why + " " + fmt(px) + " → " + ("+" if pnl >= 0 else "") +
                                    str(round(pnl, 2)) + "$")
    return pnl


def sig_new(sg_cfg, p, mid_key, t, px_now):
    usd = float(sg_cfg.get("usd", 100))
    n = len(p["entries"])
    ent = [{"px": e, "usd": round(usd / n, 2), "filled": False} for e in p["entries"]]
    sg = {"key": mid_key, "sym": p["sym"], "side": p["side"], "entries": ent,
          "stop": p["stop"], "takes": p["takes"], "takes_done": 0, "qty": 0.0, "cost": 0.0,
          "filled_qty": 0.0, "pnl": 0.0, "status": "pending", "t": t, "log": [],
          "spot_only": p.get("spot_only"), "ts": time.time()}
    long_ = p["side"] == "long"
    for e in ent:
        if e["px"] is not None:
            continue
        ref = p.get("mref")
        if px_now and ref and abs(px_now / ref - 1) > 0.2:
            e["px"] = ref                          # цена ушла от «текущей» в посте — ставлю лимит
            sg["log"].append("цена " + fmt(px_now) + " далеко от «текущей» " + fmt(ref) + " — жду " + fmt(ref))
        elif px_now and ((long_ and px_now <= p["stop"]) or (not long_ and px_now >= p["stop"])):
            e["filled"] = True                     # уже за стопом — не входим
            sg["log"].append("цена уже за стопом — вход по рынку отменён")
        elif px_now:
            _sig_fill(sg, e, px_now)
    return sg


def _sig_fill(sg, e, px):
    q = e["usd"] * (1 - SIG_FEE) / px if sg["side"] == "long" else e["usd"] / px
    e["filled"], e["fpx"] = True, px
    sg["qty"] += q
    sg["filled_qty"] += q
    sg["cost"] += e["usd"] if sg["side"] == "long" else q * px
    sg["status"] = "open"
    sg.setdefault("log", []).append("вход " + fmt(px) + " на $" + str(e["usd"]))


def sig_step(sg, hi, lo, last):
    """Один шаг по цене. Пессимистично: если в свече и стоп, и тейк — сначала стоп."""
    ev = []
    if sg["status"] == "closed":
        return ev
    long_ = sg["side"] == "long"
    hit_stop = (lo <= sg["stop"]) if long_ else (hi >= sg["stop"])
    if sg["qty"] > 0 and hit_stop:      # пессимистично: стоп раньше новых входов ниже него
        _sig_sell(sg, sg["qty"], sg["stop"], "стоп")
        for e in sg["entries"]:
            e["filled"] = True
        ev.append("стоп " + fmt(sg["stop"]))
        sg["status"] = "closed"
        return ev
    for e in sg["entries"]:
        if e["filled"]:
            continue
        px = e["px"] if e["px"] is not None else last
        if (long_ and lo <= px) or (not long_ and hi >= px):
            _sig_fill(sg, e, px)
            ev.append("вход " + fmt(px))
    if sg["qty"] > 0:
        if hit_stop:
            _sig_sell(sg, sg["qty"], sg["stop"], "стоп")
            for e in sg["entries"]:
                e["filled"] = True
            ev.append("стоп " + fmt(sg["stop"]))
        else:
            n = len(sg["takes"])
            while sg["takes_done"] < n:
                tp = sg["takes"][sg["takes_done"]]
                if (long_ and hi >= tp) or (not long_ and lo <= tp):
                    last_take = sg["takes_done"] == n - 1
                    q = sg["qty"] if last_take else sg["filled_qty"] / n
                    _sig_sell(sg, q, tp, "тейк " + str(sg["takes_done"] + 1))
                    sg["takes_done"] += 1
                    ev.append("тейк " + str(sg["takes_done"]) + " " + fmt(tp))
                    if last_take:
                        for e in sg["entries"]:
                            e["filled"] = True
                else:
                    break
    pend = [e for e in sg["entries"] if not e["filled"]]
    if sg["qty"] <= 1e-12 and not pend:
        sg["status"] = "closed"
    if sg["status"] == "pending" and time.time() - sg.get("ts", time.time()) > 45 * 86400:
        sg["status"] = "closed"
        sg["log"].append("не вошли за 45 дней")
        ev.append("отмена: цена не дошла до входа за 45 дней")
    return ev


def sig_apply_update(sg, upd, last):
    act, val = upd
    if act == "be" and sg["qty"] > 0:
        avg = sg["cost"] / sg["qty"]
        sg["stop"] = round(avg, 10)
        return "стоп в безубыток " + fmt(avg)
    if act == "stop" and val:
        sg["stop"] = val
        return "стоп перенесён на " + fmt(val)
    if act == "part" and sg["qty"] > 0 and last:
        _sig_sell(sg, sg["qty"] * val / 100.0, last, "фикс " + str(val) + "%")
        return "зафиксировано " + str(val) + "% по " + fmt(last)
    if act in ("stopped", "close"):
        for e in sg["entries"]:
            e["filled"] = True
        if sg["qty"] > 0 and last:
            px = sg["stop"] if act == "stopped" and abs(last / sg["stop"] - 1) < 0.03 else last
            _sig_sell(sg, sg["qty"], px, "закрыто по каналу")
        sg["status"] = "closed"
        return "сделка закрыта по каналу" + (" (стоп)" if act == "stopped" else "")
    return None


def _sig_card(sg, p, item, last, listed, cfg):
    long_ = sg["side"] == "long"
    ent = []
    for e in sg["entries"]:
        ent.append(("рынок" if e["px"] is None else fmt(e["px"])) + " $" + str(e["usd"]) +
                   (" ✅" if e["filled"] else ""))
    rr = ""
    ref = next((e.get("fpx") or e["px"] for e in sg["entries"] if (e.get("fpx") or e["px"])), last)
    if ref and sg["takes"]:
        risk = abs(ref / sg["stop"] - 1)
        rew = abs(sg["takes"][-1] / ref - 1)
        rr = " | риск −" + str(round(risk * 100)) + "%, цель +" + str(round(rew * 100)) + \
             "%, R/R " + str(round(rew / risk, 1) if risk else "∞")
    tg_ = cfg.get("targets_usd", TARGETS_USD)
    note = []
    if not long_:
        note.append("⚠️ шорт — на споте не исполнимо, только учёт")
    if listed is False:
        note.append("⚠️ на BingX спот такой пары не нашёл")
    if sg["sym"] in tg_:
        note.append("ℹ️ " + sg["sym"] + " уже в твоём плане (цель $" + str(tg_[sg["sym"]]) + ")")
    quote = "\n".join(l for l in item["text"].split("\n") if l.strip())[:350]
    return ("\U0001F4DD <b>Сигнал ММ (тест)</b>: #" + sg["sym"] + " " +
            ("лонг" if long_ else "шорт") + (" · только спот" if sg.get("spot_only") else "") +
            (" · сейчас $" + fmt(last) if last else "") +
            "\nВход: " + " · ".join(ent) +
            "\nТейк: " + " / ".join(fmt(x) for x in sg["takes"]) + " · Стоп: " + fmt(sg["stop"]) + rr +
            ("\n" + "\n".join(note) if note else "") +
            "\n\n<i>" + quote.replace("<", "‹") + "</i>\n\nВиртуально $" +
            str(round(sum(e["usd"] for e in sg["entries"]))) + ", денег не трачу. Счёт: /signals")


def sig_process(cfg, state, items, price_fn=None, listed_fn=None, now_ts=None):
    """Разбор постов: новые сигналы, правки, комментарии. Возвращает сообщения."""
    price_fn = price_fn or (lambda s: sig_price(s))
    listed_fn = listed_fn or bx_listed
    st = state.setdefault("sig", {"book": {}, "seen": {}, "authors": [], "init": False})
    book, seen = st["book"], st["seen"]
    authors = set(st.get("authors", [])) | set(str(x) for x in _sig_cfg(cfg).get("authors", []))
    first = not st.get("init")
    msgs = []
    for it in items:
        key = it["src"] + ":" + str(it["mid"])
        h = _hl2.md5(it["text"].encode()).hexdigest()[:10]
        if seen.get(key) == h:
            continue
        seen[key] = h
        p = parse_signal(it["text"])
        if p and authors and it.get("sender") not in authors and not it.get("photo"):
            p = None                              # чужой текст в формате сетапа без графика
        if p:
            if it.get("sender") and it.get("photo"):
                authors.add(it["sender"])
            if key in book:                       # правка исходного поста
                sg = book[key]
                if sg.get("status") not in ("open", "pending", "closed"):
                    continue
                if p["closed"] and sg["status"] != "closed":
                    pr = price_fn(sg["sym"])
                    r = sig_apply_update(sg, ("close", None), pr[2] if pr else None)
                    msgs.append("\U0001F4DD #" + sg["sym"] + ": пост изменён — " + r + _sig_res(sg))
                elif sg["status"] != "closed":
                    ch = []
                    if p["stop"] != sg["stop"]:
                        ch.append("стоп " + fmt(sg["stop"]) + " → " + fmt(p["stop"]))
                        sg["stop"] = p["stop"]
                    if p["takes"] != sg["takes"]:
                        ch.append("тейк " + "/".join(fmt(x) for x in sg["takes"]) + " → " +
                                  "/".join(fmt(x) for x in p["takes"]))
                        sg["takes"] = p["takes"]
                    if ch:
                        msgs.append("\U0001F4DD #" + sg["sym"] + ": пост изменён — " + "; ".join(ch))
                continue
            if first or p["closed"]:
                book[key] = {"key": key, "sym": p["sym"], "status": "archive", "t": it["t"]}
                continue
            opened = [s for s in book.values() if s.get("status") in ("open", "pending")]
            if len(opened) >= int(_sig_cfg(cfg).get("max_open", 5)):
                msgs.append("\U0001F4DD Сигнал #" + p["sym"] + " пропущен: уже " + str(len(opened)) +
                            " открытых (лимит /signals max N)")
                book[key] = {"key": key, "sym": p["sym"], "status": "skipped", "t": it["t"]}
                continue
            pr = price_fn(p["sym"])
            last = pr[2] if pr else None
            sg = sig_new(_sig_cfg(cfg), p, key, it["t"], last)
            if p["market"] and not last:
                sg["log"].append("нет цены — вход по рынку при первой цене")
            book[key] = sg
            msgs.append(_sig_card(sg, p, it, last, listed_fn(p["sym"]), cfg))
            continue
        # комментарий: ответ на пост сделки или пост с тикером открытой сделки
        if first or (authors and it.get("sender") not in authors):
            continue
        tgt = None
        if it.get("reply") and (it["src"] + ":" + str(it["reply"])) in book:
            tgt = book[it["src"] + ":" + str(it["reply"])]
        else:
            sym = _sig_ticker(it["text"])
            if sym:
                cand = [s for s in book.values() if s.get("sym") == sym and
                        s.get("status") in ("open", "pending")]
                tgt = cand[-1] if cand else None
        if not tgt or tgt.get("status") not in ("open", "pending"):
            continue
        upd = parse_update(it["text"])
        quote = it["text"].strip().replace("\n", " ")[:160].replace("<", "‹")
        if not upd:
            msgs.append("\U0001F4DD #" + tgt["sym"] + " комментарий в канале (действие не распознал, "
                        "счёт не меняю):\n<i>" + quote + "</i>")
            continue
        pr = price_fn(tgt["sym"])
        r = sig_apply_update(tgt, upd, pr[2] if pr else None)
        if r:
            msgs.append("\U0001F4DD #" + tgt["sym"] + ": " + r + _sig_res(tgt) + "\n<i>" + quote + "</i>")
    st["authors"] = sorted(authors)
    st["init"] = True
    if len(seen) > 600:
        for k in sorted(seen, key=lambda x: int(x.split(":")[1]))[:len(seen) - 600]:
            seen.pop(k, None)
    return msgs


def _sig_res(sg):
    if sg.get("status") != "closed":
        return ""
    return " | итог " + ("+" if sg.get("pnl", 0) >= 0 else "") + str(round(sg.get("pnl", 0), 2)) + "$"


def sig_tick(cfg, state, price_fn=None):
    """Проверка цен по открытым тестовым сделкам."""
    st = state.get("sig", {})
    msgs = []
    now_ms = int(time.time() * 1000)
    for sg in st.get("book", {}).values():
        if sg.get("status") not in ("open", "pending"):
            continue
        since = int(sg.get("chk", sg.get("ts", time.time())) * 1000)
        pr = (price_fn or (lambda s, a: sig_price(s, a)))(sg["sym"], since)
        if not pr:
            continue
        sg["chk"] = now_ms / 1000.0
        sg["last"] = pr[2]
        ev = sig_step(sg, *pr)
        if ev:
            msgs.append("\U0001F4DD #" + sg["sym"] + " (тест): " + ", ".join(ev) + _sig_res(sg))
    return msgs


def maybe_signals(cfg, state):
    sc = _sig_cfg(cfg)
    if not sc.get("on", True) or not cfg.get("tg_reader", {}).get("enabled"):
        return []
    if time.time() - float(state.get("sig_t", 0)) < 900:
        return []
    state["sig_t"] = time.time()
    msgs = []
    try:
        msgs += sig_process(cfg, state, sig_fetch(cfg, state))
    except Exception as e:
        print("[sig] process", e, flush=True)
    try:
        msgs += sig_tick(cfg, state)
    except Exception as e:
        print("[sig] tick", e, flush=True)
    save_json(STATE_FILE, state)
    return msgs


def cmd_signals(cfg, state, a):
    sc = _sig_cfg(cfg)
    if a and a[0] in ("on", "off"):
        sc["on"] = a[0] == "on"
        save_json(CONFIG_FILE, cfg)
        return "Сигналы ММ: " + ("ВКЛ" if sc["on"] else "ВЫКЛ")
    if len(a) == 2 and a[0] in ("risk", "риск", "deposit", "депозит"):
        try:
            v = float(a[1].replace("$", "").replace(",", "."))
        except ValueError:
            return "Формат: /signals risk 10 или /signals deposit 500"
        _sig_fut(cfg)["risk" if a[0] in ("risk", "риск") else "deposit"] = v
        save_json(CONFIG_FILE, cfg)
        f = _sig_fut(cfg)
        return ("Фьючерсы: депозит $" + str(int(f["deposit"])) + ", риск $" + str(int(f["risk"])) +
                " на сделку (" + str(round(f["risk"] / f["deposit"] * 100, 1)) + "%)")
    if len(a) == 2 and a[0] in ("usd", "max"):
        sc["usd" if a[0] == "usd" else "max_open"] = float(a[1]) if a[0] == "usd" else int(a[1])
        save_json(CONFIG_FILE, cfg)
        return "Готово: " + a[0] + " = " + a[1]
    if a and a[0] in ("history", "история"):
        d = int(a[1]) if len(a) > 1 and a[1].isdigit() else 30
        return cmd_sig_history(cfg, state, min(max(d, 3), 45))
    if a and a[0] in ("open", "открытые", "сделки"):
        h = state.get("sig", {}).get("history") or {}
        try:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(h["t"])).total_seconds() if h.get("t") else 1e9
        except Exception:
            age = 1e9
        if not h.get("res") or age > 6 * 3600:          # разбор старше 6 часов — обновляю сам
            send(cfg, "\u23F3 Обновляю сделки по каналу ММ (до минуты)…")
            cmd_sig_history(cfg, state, 45)
            h = state.get("sig", {}).get("history") or {}
            if not h.get("res"):
                return "Не смог прочитать канал ММ (проверь /src и вход в Telegram-читалку)"
        real = ""
        try:
            real = bx_futures_text(cfg)
        except Exception as e:
            real = "BingX: " + str(e)[:100]
        return ((real + "\n\n") if real else "") + sig_open_report(h["res"], _sig_px_now, h.get("t"))
    if a and a[0] == "now":
        state["sig_t"] = 0
        return "\n".join(maybe_signals(cfg, state)) or "Новых сигналов и событий нет"
    book = state.get("sig", {}).get("book", {})
    op = [s for s in book.values() if s.get("status") in ("open", "pending")]
    cl = [s for s in book.values() if s.get("status") == "closed"]
    out = ["\U0001F4DD <b>ТЕСТОВЫЙ СЧЁТ: сигналы ММ</b> (по $" + str(int(sc.get("usd", 100))) +
           " на сделку, комиссия 0.1%)"]
    unreal = 0.0
    for s in op:
        u = 0.0
        if s.get("qty") and s.get("last"):
            avg = s["cost"] / s["qty"]
            u = (s["last"] - avg) * s["qty"] if s["side"] == "long" else (avg - s["last"]) * s["qty"]
        unreal += u
        out.append(("🟢 " if s["status"] == "open" else "⏳ ") + "#" + s["sym"] + " " +
                   ("лонг" if s["side"] == "long" else "шорт") + " с " + s["t"][5:10] +
                   (" | сейчас " + fmt(s["last"]) if s.get("last") else "") +
                   " | стоп " + fmt(s["stop"]) +
                   (" | в позиции " + ("+" if u >= 0 else "") + str(round(u, 1)) + "$" if s.get("qty") else " | ждёт входа") +
                   (" | зафикс. " + str(round(s.get("pnl", 0), 1)) + "$" if s.get("pnl") else ""))
    real = sum(s.get("pnl", 0) for s in cl) + sum(s.get("pnl", 0) for s in op)
    wins = sum(1 for s in cl if s.get("pnl", 0) > 0)
    entered = [s for s in cl if s.get("filled_qty")]
    out.append("\nЗакрыто: " + str(len(entered)) + " (в плюс " + str(wins) + ")" +
               " | не вошли: " + str(len(cl) - len(entered)))
    out.append("Итог: зафиксировано " + ("+" if real >= 0 else "") + str(round(real, 1)) +
               "$, в открытых " + ("+" if unreal >= 0 else "") + str(round(unreal, 1)) + "$")
    arch = sum(1 for s in book.values() if s.get("status") == "archive")
    if arch:
        out.append("Старые посты до включения (не считаю): " + str(arch))
    out.append("\n/signals history 30 — разбор сетапов канала за 30 дней (и как это было бы с плечом)"
               "\n/signals open — открытые сделки из разбора: вход, стоп, тейки, расстояние от цены"
               "\n/signals now — проверить канал | usd N | max N | on/off | risk N | deposit N")
    return "\n".join(out)


# --- BingX: только чтение ---
BX_URL = "https://open-api.bingx.com"


def bx_signed(cfg, path, params=None):
    k = cfg.get("bingx") or {}
    if not k.get("key") or not k.get("secret"):
        raise RuntimeError("ключ BingX не задан: /bingx KEY SECRET")
    p = dict(params or {})
    p["timestamp"] = int(time.time() * 1000)
    qs = "&".join(str(x) + "=" + str(p[x]) for x in sorted(p))
    sig = _hmac.new(k["secret"].encode(), qs.encode(), _hl2.sha256).hexdigest()
    req = urllib.request.Request(BX_URL + path + "?" + qs + "&signature=" + sig,
                                 headers={"X-BX-APIKEY": k["key"], "User-Agent": "cm/10"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())


def cmd_bingx(cfg, state, a):
    if len(a) == 2:
        cfg["bingx"] = {"key": a[0].strip(), "secret": a[1].strip()}
        save_json(CONFIG_FILE, cfg)
        return ("\U0001F511 Ключ BingX сохранён (сообщение с ключом удалил).\n"
                "Проверка: /bingx")
    if a and a[0] == "del":
        cfg.pop("bingx", None)
        save_json(CONFIG_FILE, cfg)
        return "Ключ BingX удалён из бота"
    try:
        d = bx_signed(cfg, "/openApi/spot/v1/account/balance")
    except Exception as e:
        return "BingX: " + str(e)[:200]
    if int(d.get("code", 0) or 0) != 0:
        return "BingX ответил ошибкой: " + str(d.get("msg") or d)[:200]
    bal = (d.get("data") or {}).get("balances") or []
    rows = [b for b in bal if float(b.get("free", 0) or 0) + float(b.get("locked", 0) or 0) > 0]
    out = ["\U0001F3E6 <b>BingX спот</b>\n" +
           ("\n".join(b["asset"] + ": " + fmt(float(b.get("free", 0) or 0)) +
                      (" (в ордерах " + fmt(float(b["locked"])) + ")" if float(b.get("locked", 0) or 0) else "")
                      for b in rows) or "пусто")]
    out.append(bx_futures_text(cfg))
    return "\n\n".join(x for x in out if x)


def bx_futures(cfg):
    """Фьючерсы (бессрочные, USDT-M): баланс и открытые позиции. Только чтение."""
    bal = None
    for path in ("/openApi/swap/v2/user/balance", "/openApi/swap/v3/user/balance"):
        try:
            d = bx_signed(cfg, path)
        except Exception:
            continue
        if int(d.get("code", 0) or 0) != 0:
            continue
        x = d.get("data")
        if isinstance(x, dict) and isinstance(x.get("balance"), dict):
            x = x["balance"]
        if isinstance(x, list):
            x = next((b for b in x if (b.get("asset") or "").upper() in ("USDT", "USDC")), x[0] if x else None)
        if isinstance(x, dict):
            bal = x
            break
    pos = []
    try:
        d = bx_signed(cfg, "/openApi/swap/v2/user/positions")
        if int(d.get("code", 0) or 0) == 0:
            pos = [p for p in (d.get("data") or []) if abs(float(p.get("positionAmt", 0) or 0)) > 0]
    except Exception:
        pass
    return bal, pos


def bx_futures_text(cfg):
    if not (cfg.get("bingx") or {}).get("key"):
        return ""
    bal, pos = bx_futures(cfg)
    if bal is None and not pos:
        return "Фьючерсы: нет доступа (у ключа нет права на фьючерсы или счёт не открыт)"
    out = ["\U0001F4C8 <b>BingX фьючерсы</b>"]
    if bal:
        out.append("Баланс " + fmt(_sig(float(bal.get("balance", 0) or 0))) + " " + (bal.get("asset") or "USDT") +
                   " | свободно " + fmt(_sig(float(bal.get("availableMargin", 0) or 0))) +
                   " | нереализ. " + fmt(_sig(float(bal.get("unrealizedProfit", 0) or 0), 3)))
    for p in pos:
        amt = float(p.get("positionAmt", 0) or 0)
        side = (p.get("positionSide") or ("LONG" if amt > 0 else "SHORT")).upper()
        out.append(("\U0001F7E2 " if side == "LONG" else "\U0001F534 ") + (p.get("symbol") or "?") + " " +
                   ("лонг" if side == "LONG" else "шорт") + " x" + str(p.get("leverage", "?")) +
                   " | вход " + fmt(_sig(float(p.get("avgPrice", 0) or 0))) +
                   (" | ликв. " + fmt(_sig(float(p["liquidationPrice"]))) if p.get("liquidationPrice") else "") +
                   " | P&L " + fmt(_sig(float(p.get("unrealizedProfit", 0) or 0), 3)) + "$")
    if not pos:
        out.append("Открытых позиций нет")
    return "\n".join(out)


def cmd_ip():
    try:
        return "IP сервера: <code>" + _get("https://api.ipify.org?format=json")["ip"] + \
               "</code>\nЕго вставь в поле IP при создании ключа BingX"
    except Exception as e:
        return "Не смог узнать IP: " + str(e)[:100]


# ---------- v10.3: разбор сетапов ММ задним числом ----------
def _tms(t):
    try:
        return int(datetime.strptime(t, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp() * 1000)
    except Exception:
        return 0


def sig_candles(sym, start_ms):
    """4ч-свечи (t,o,h,l,c) от start_ms: Crypto.com, иначе BingX."""
    out = []
    try:
        q = urllib.parse.urlencode({"instrument_name": sym + "_USD", "timeframe": "4h", "count": 300})
        rows = _get(CDC_CANDLES + "?" + q).get("result", {}).get("data", [])
        out = [(int(r["t"]), float(r["o"]), float(r["h"]), float(r["l"]), float(r["c"])) for r in rows]
    except Exception as e:
        print("[sigbt] cdc", sym, e, flush=True)
    if not out:
        for path in ("/openApi/spot/v2/market/kline", "/openApi/spot/v1/market/kline"):
            try:
                d = _get(BX_URL + path + "?symbol=" + sym + "-USDT&interval=4h&limit=300")
                rows = d.get("data") or []
                out = [(int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4])) for r in rows]
                if out:
                    break
            except Exception as e:
                print("[sigbt] bingx", sym, path, e, flush=True)
    out.sort()
    return [c for c in out if c[0] + 4 * 3600 * 1000 > start_ms]


def sig_backtest(items, candles_fn, usd=100.0):
    """Переигрывает сетапы и комментарии по свечам. Возвращает список результатов."""
    items = sorted(items, key=lambda x: (x["src"], x["mid"]))
    authors = {it["sender"] for it in items if it.get("photo") and it.get("sender") and parse_signal(it["text"])}
    sigs, comments = [], []
    for it in items:
        p = parse_signal(it["text"])
        if p and (it.get("photo") or it.get("sender") in authors):
            sigs.append((it, p))
            continue
        if it.get("sender") in authors:
            u = parse_update(it["text"])
            if u:
                comments.append((it, u))
    res = []
    for k, (it, p) in enumerate(sigs):
        t0 = _tms(it["t"])
        nxt = min([_tms(j["t"]) for j, q in sigs[k + 1:] if q["sym"] == p["sym"]] or [10 ** 15])
        mine = [(_tms(c["t"]), u) for c, u in comments
                if t0 < _tms(c["t"]) < nxt and (c.get("reply") == it["mid"] or _sig_ticker(c["text"]) == p["sym"])]
        cs = candles_fn(p["sym"], t0)
        r = {"sym": p["sym"], "side": p["side"], "t": it["t"], "mid": it["mid"], "pnl": 0.0,
             "status": "нет цен", "edited_closed": p["closed"], "invested": 0.0}
        if not cs:
            res.append(r)
            continue
        sg = sig_new({"usd": usd}, p, "bt", it["t"], cs[0][1])
        sg["ts"] = time.time()
        ci = 0
        for c in cs:
            while ci < len(mine) and mine[ci][0] <= c[0]:
                sig_apply_update(sg, mine[ci][1], c[1])
                ci += 1
            if sg["status"] == "closed":
                break
            sig_step(sg, c[2], c[3], c[4])
            if sg["status"] == "closed":
                break
        last = cs[-1][4]
        while ci < len(mine) and sg["status"] != "closed":
            sig_apply_update(sg, mine[ci][1], last)
            ci += 1
        unreal = 0.0
        if sg["qty"] > 0:
            avg = sg["cost"] / sg["qty"]
            unreal = (last - avg) * sg["qty"] if sg["side"] == "long" else (avg - last) * sg["qty"]
        fe = [e for e in sg["entries"] if e.get("fpx")]
        inv_ = sum(e["usd"] for e in fe)
        avg_ = (sum(e["usd"] for e in fe) / sum(e["usd"] / e["fpx"] for e in fe)) if fe else None
        stop_pct = abs(avg_ - p["stop"]) / avg_ if avg_ else None
        risk_ = inv_ * stop_pct if stop_pct else None
        r.update({"pnl": round(sg.get("pnl", 0.0), 2), "unreal": round(unreal, 2),
                  "invested": round(inv_, 2), "lev": p.get("lev"),
                  "entry": _sig(avg_, 6) if avg_ else None, "stop0": p["stop"], "stop_now": sg["stop"],
                  "takes": list(sg["takes"]), "takes_done": sg["takes_done"],
                  "wait": [e["px"] for e in sg["entries"] if not e.get("filled") and e.get("px")],
                  "stop_pct": round(stop_pct, 4) if stop_pct else None,
                  "R": round((sg.get("pnl", 0.0) + unreal) / risk_, 2) if risk_ else None,
                  "log": sg.get("log", []), "last": last})
        if sg["status"] == "closed":
            how = sg["log"][-1] if sg.get("log") else ""
            r["status"] = ("стоп" if "стоп" in how else "тейк" if "тейк" in how else
                           "закрыта каналом" if "канал" in how else "не вошли" if not r["invested"] else "закрыта")
        else:
            r["status"] = "открыта" if sg["qty"] > 0 else "ждёт входа"
        res.append(r)
    return res


def sig_lev_block(res, deposit=500.0, risk=10.0):
    """Как выглядел бы период на фьючерсах: фиксированный риск $ на сделку, изолированная маржа."""
    tr = [r for r in sorted(res, key=lambda x: x["t"]) if r.get("R") is not None]
    if not tr:
        return []
    eq = peak = dd = 0.0
    streak = worst = 0
    for r in tr:
        eq += r["R"] * risk
        peak = max(peak, eq)
        dd = min(dd, eq - peak)
        streak = streak + 1 if r["R"] < 0 else 0
        worst = max(worst, streak)
    sp = sorted(r["stop_pct"] for r in tr)
    med = sp[len(sp) // 2]
    lmax = 0.8 / (med + 0.005)
    liq = [r for r in tr if r.get("lev") and r["stop_pct"] > 1.0 / r["lev"] - 0.005]
    levs = sorted({r["lev"] for r in tr if r.get("lev")})
    tot = sum(r["R"] for r in tr)
    return ["", "<b>На фьючерсах с плечом</b> (депозит $" + str(int(deposit)) + ", риск $" + str(int(risk)) +
            " на сделку = " + str(round(risk / deposit * 100, 1)) + "%, изолированная маржа)",
            "Итог: " + ("+" if tot >= 0 else "") + str(round(tot, 1)) + "R = <b>" + ("+" if tot >= 0 else "") +
            str(round(tot * risk)) + "$</b> (" + _pct(tot * risk / deposit * 100) + " депозита) за " + str(len(tr)) + " сделок",
            "Худшая серия: " + str(worst) + " в минус подряд | макс. просадка " + str(round(dd)) + "$ (" +
            _pct(dd / deposit * 100) + ")",
            "Стоп в среднем в " + str(round(med * 100, 1)) + "% от входа → объём ~$" + str(round(risk / med)) +
            " на сделку; плечо выше ~" + str(int(lmax)) + "x на таких стопах — ликвидация раньше стопа",
            ("Плечо в сигналах: " + ", ".join(str(x) + "x" for x in levs) +
             ("; ликвидация раньше стопа была бы в " + str(len(liq)) + " сделк. (" +
              ", ".join("#" + r["sym"] for r in liq[:6]) + ")" if liq else "; с ним стопы срабатывают до ликвидации"))
            if levs else "Плечо в постах не нашёл — пришли пример сетапа с плечом, научу бота его читать",
            "Комиссия посчитана как на споте (0.1%), на фьючерсах она ниже; плата за удержание (funding) не учтена"]


def sig_report(res, days, usd=100.0):
    if not res:
        return "За " + str(days) + " дн. сетапов в формате «Точка входа / Тейк / Стоп» не нашёл"
    ent = [r for r in res if r.get("invested")]
    closed = [r for r in ent if r["status"] not in ("открыта", "ждёт входа")]
    wins = [r for r in closed if r["pnl"] > 0]
    loss = [r for r in closed if r["pnl"] <= 0]
    real = sum(r["pnl"] for r in res)
    unreal = sum(r.get("unreal", 0) for r in res)
    inv = sum(r["invested"] for r in res)
    pf = (sum(r["pnl"] for r in wins) / -sum(r["pnl"] for r in loss)) if loss and sum(r["pnl"] for r in loss) else None
    out = ["\U0001F4CA <b>Сетапы ММ за " + str(days) + " дн.</b> (по $" + str(int(usd)) +
           " на сделку, комиссия 0.1%, 4ч-свечи)",
           "Сетапов: " + str(len(res)) + " (лонг " + str(sum(1 for r in res if r["side"] == "long")) +
           ", шорт " + str(sum(1 for r in res if r["side"] == "short")) + ") | вошли " + str(len(ent)),
           "Закрыто: " + str(len(closed)) + " — в плюс " + str(len(wins)) + ", в минус " + str(len(loss)) +
           " | открыто " + str(sum(1 for r in res if r["status"] == "открыта")),
           "<b>Итог: " + ("+" if real + unreal >= 0 else "") + str(round(real + unreal, 1)) + "$</b> на $" +
           str(round(inv)) + " вложенных (зафиксировано " + str(round(real, 1)) + "$, в открытых " +
           str(round(unreal, 1)) + "$)"]
    if wins or loss:
        out.append("Средний плюс " + (("+" + str(round(sum(r["pnl"] for r in wins) / len(wins), 1)) + "$") if wins else "—") +
                   ", средний минус " + ((str(round(sum(r["pnl"] for r in loss) / len(loss), 1)) + "$") if loss else "—") +
                   (", профит-фактор " + str(round(pf, 2)) if pf else ""))
    out.append("")
    icon = {"тейк": "✅", "стоп": "❌", "открыта": "🟢", "ждёт входа": "⏳", "не вошли": "▫️",
            "нет цен": "❔", "закрыта каналом": "☑️", "закрыта": "☑️"}
    for r in sorted(res, key=lambda x: x["t"]):
        tot = r["pnl"] + r.get("unreal", 0)
        out.append(icon.get(r["status"], "•") + " #" + r["sym"] + " " + ("лонг" if r["side"] == "long" else "шорт") +
                   " " + r["t"][8:10] + "." + r["t"][5:7] + ": " + r["status"] +
                   ((" " + ("+" if tot >= 0 else "") + str(round(tot, 1)) + "$") if r.get("invested") else ""))
    noprice = [r["sym"] for r in res if r["status"] == "нет цен"]
    out.append("\nОговорки: правленые посты видны только в последней редакции; удалённые — не видны; "
               "внутри 4ч-свечи при касании и стопа, и тейка считаю стоп" +
               ("; нет истории цен: " + ", ".join(sorted(set(noprice))) if noprice else ""))
    return "\n".join(out)


def sig_open_report(res, price_fn, hist_t=None):
    """Открытые и ждущие входа сделки из последнего разбора: вход, стоп, тейки, расстояния от текущей цены."""
    rows = [r for r in res if r.get("status") in ("открыта", "ждёт входа")]
    if not rows:
        return "Открытых сделок в последнем разборе нет. Обновить: /signals history 45"
    out = ["\U0001F4CB <b>Открытые сделки ММ</b> (по разбору" + (" от " + hist_t[:16].replace("T", " ") if hist_t else "") +
           ", цена — сейчас)"]
    for r in sorted(rows, key=lambda x: x["t"]):
        long_ = r["side"] == "long"
        sgn = 1 if long_ else -1
        p = None
        try:
            p = price_fn(r["sym"])
        except Exception:
            p = None
        p = p or r.get("last")
        head = ("\U0001F7E2 " if r["status"] == "открыта" else "\u23F3 ") + "<b>#" + r["sym"] + "</b> " + \
            ("лонг" if long_ else "шорт") + " с " + r["t"][8:10] + "." + r["t"][5:7] + \
            (" · в посте x" + str(r["lev"]) if r.get("lev") else "")
        lines = [head]

        def dist(x):
            return _pct((x / p - 1) * 100) if p and x else "—"
        if r["status"] == "открыта" and r.get("entry"):
            res_pct = (p / r["entry"] - 1) * 100 * sgn if p else None
            stop_pct0 = abs(r["entry"] - r["stop0"]) / r["entry"] * 100
            lines.append("   вход " + fmt(r["entry"]) + " → сейчас " + (fmt(_sig(p)) if p else "?") + " (" + _pct(res_pct) +
                         (", " + ("+" if res_pct >= 0 else "") + str(round(res_pct / stop_pct0, 2)) + "R" if res_pct is not None and stop_pct0 else "") + ")")
        else:
            lines.append("   ждёт входа: " + ", ".join(fmt(x) + " (" + dist(x) + ")" for x in r.get("wait", [])) +
                         " · сейчас " + (fmt(_sig(p)) if p else "?"))
        st = r.get("stop_now")
        ent_ = r.get("entry") or (r.get("wait") or [None])[0]
        if st and ent_ and ((long_ and st < ent_ * 0.3) or (not long_ and st > ent_ * 3)):
            lines.append("   \u26A0\uFE0F стоп похоже прочитан неверно — сверь с постом")
        lines.append("   стоп " + fmt(st) + " (" + dist(st) + ")" +
                     (" — перенесён с " + fmt(r["stop0"]) if st and r.get("stop0") and st != r["stop0"] else ""))
        tk = r.get("takes", [])[r.get("takes_done", 0):]
        if tk:
            lines.append("   тейк" + ("и" if len(tk) > 1 else "") + " " + ", ".join(fmt(x) + " (" + dist(x) + ")" for x in tk) +
                         (" · взято тейков: " + str(r["takes_done"]) if r.get("takes_done") else ""))
        out.append("\n".join(lines))
    out.append("\n% — расстояние от текущей цены. R — результат в долях риска до первоначального стопа. "
               "Если ММ закрыл сделку фразой, которую бот не понял, она будет числиться открытой — сверяй с каналом.")
    return "\n".join(out)


def _sig_px_now(sym):
    cs = sig_candles(sym, int(time.time() * 1000) - 12 * 3600 * 1000)
    return cs[-1][4] if cs else None


def _sig_fut(cfg):
    return _sig_cfg(cfg).setdefault("fut", {"deposit": 500, "risk": 10})


def cmd_sig_history(cfg, state, days=30):
    items = sig_fetch(cfg, state, limit=4000, since_days=days)
    if not items:
        return "Не смог прочитать канал ММ (проверь /src и вход в Telegram-читалку)"
    res = sig_backtest(items, sig_candles, float(_sig_cfg(cfg).get("usd", 100)))
    state.setdefault("sig", {})["history"] = {"t": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                             "days": days, "res": res[-60:]}
    save_json(STATE_FILE, state)
    f = _sig_fut(cfg)
    return sig_report(res, days, float(_sig_cfg(cfg).get("usd", 100))) + \
        "\n".join(sig_lev_block(res, float(f["deposit"]), float(f["risk"])))


# ---------- v10.4: подбор монет под спотовый грид (топ-100, проверка на прошлых периодах) ----------
GRID_FEE = 0.001            # BingX спот 0.1% за сделку
GRID_STEP = 0.025           # целевой шаг сетки 2.5%
GRID_STABLE = {"USDT", "USDC", "DAI", "FDUSD", "USDE", "PYUSD", "TUSD", "USD1", "EUR", "EURC", "USDS",
               "GBP", "BUSD", "USDP", "FRAX", "RLUSD", "USDG", "XAUT", "PAXG", "WBTC", "WETH", "STETH",
               "CDCETH", "LCRO", "CBBTC", "WBETH"}


def grid_sim(path, lo, hi, n, cap=1000.0, fee=GRID_FEE):
    """Спотовый геометрический грид по пути цены. → (итог $, заработок сетки $, сделок, держать $, % пути в коридоре)."""
    if not path or lo <= 0 or hi <= lo or n < 2:
        return 0.0, 0.0, 0, 0.0, 0.0
    lv = [lo * (hi / lo) ** (i / n) for i in range(n + 1)]
    p0 = path[0]
    per = cap / n
    hold = {}
    coin = 0.0
    usdt = cap
    for i in range(n):                       # уровни выше цены — покупаем монету на старте
        if lv[i + 1] > p0:
            q = per / lv[i + 1]
            hold[i] = q
            coin += q
            usdt -= q * p0 * (1 + fee)
    gp, trips, inside, p = 0.0, 0, 0, p0
    for x in path[1:]:
        if lo <= x <= hi:
            inside += 1
        for i in range(n):
            buy, sell = lv[i], lv[i + 1]
            if i not in hold and x <= buy < p:
                q = per / buy
                hold[i] = q
                coin += q
                usdt -= per * (1 + fee)
            elif i in hold and p < sell <= x:
                q = hold.pop(i)
                coin -= q
                usdt += q * sell * (1 - fee)
                gp += q * sell * (1 - fee) - per * (1 + fee)
                trips += 1
        p = x
    return (usdt + coin * p - cap, gp, trips, (p / p0 - 1) * cap,
            inside / max(1, len(path) - 1) * 100)


def _ohlc_path(cs):
    """Дневные свечи → путь цены: O→L→H→C (зелёная) или O→H→L→C (красная)."""
    out = [cs[0][1]]
    for _, o, h, l, c in cs:
        out += [l, h, c] if c >= o else [h, l, c]
    return out


def _gq(xs, q):
    xs = sorted(xs)
    if not xs:
        return 0.0
    k = (len(xs) - 1) * q
    f = int(k)
    return xs[f] + (xs[min(f + 1, len(xs) - 1)] - xs[f]) * (k - f)


def grid_params(cs):
    """Коридор по прошлым 30 дням: 5-й процентиль минимумов … 95-й максимумов, шаг ≈2.5%."""
    lo = _gq([c[3] for c in cs], 0.05)
    hi = _gq([c[2] for c in cs], 0.95)
    if lo <= 0 or hi <= lo * 1.04:
        return None
    n = int(round(math.log(hi / lo) / math.log(1 + GRID_STEP)))
    return lo, hi, max(4, min(40, n))


def grid_walk(cs, look=30, test=30, stride=15):
    """Проверка «вперёд»: коридор по 30 дням → торгуем следующие 30. Только то, что знали в моменте."""
    res = []
    i = look
    while i + test <= len(cs):
        gp_ = grid_params(cs[i - look:i])
        if gp_:
            lo, hi, n = gp_
            tot, g, tr, hold, ins = grid_sim(_ohlc_path(cs[i:i + test]), lo, hi, n)
            res.append({"tot": tot / 10, "grid": g / 10, "hold": hold / 10, "in": ins, "tr": tr})
        i += stride
    return res


def grid_score(cs):
    w = grid_walk(cs)
    if len(w) < 3:
        return None
    grid = [x["grid"] for x in w]
    tot = [x["tot"] for x in w]
    ins = [x["in"] for x in w]
    last = cs[-30:]
    path = sum(abs(math.log(last[k][4] / last[k - 1][4])) for k in range(1, len(last)))
    er = abs(math.log(last[-1][4] / last[0][4])) / path if path else 1
    cur = grid_params(last)
    return {"n": len(w), "grid_med": _gq(grid, 0.5), "tot_med": _gq(tot, 0.5), "tot_worst": min(tot),
            "win": sum(1 for x in tot if x > 0) / len(tot) * 100, "in_med": _gq(ins, 0.5),
            "excess": _gq([x["tot"] - x["hold"] for x in w], 0.5), "er": er, "cur": cur,
            "price": cs[-1][4],
            # итоговый балл: заработок сетки, штраф за худший месяц и за вылеты из коридора, бонус за «пилу» сейчас
            "score": _gq(grid, 0.5) + 0.25 * min(tot) + 0.03 * (_gq(ins, 0.5) - 70) - 3 * er}


def grid_universe(top=100):
    d = _get("https://api.crypto.com/exchange/v1/public/get-tickers")
    rows = d.get("result", {}).get("data", [])
    best = {}
    for r in rows:
        i = r.get("i", "")
        if "-PERP" in i or "_" not in i:
            continue
        base, quote = i.split("_", 1)
        if quote not in ("USD", "USDT") or base in GRID_STABLE or base.endswith(("3L", "3S", "UP", "DOWN")):
            continue
        vv = float(r.get("vv") or 0)
        if vv > best.get(base, ("", 0))[1]:
            best[base] = (i, vv)
    return sorted(((b, x[0], x[1]) for b, x in best.items()), key=lambda z: -z[2])[:top]


def _daily300(inst):
    q = urllib.parse.urlencode({"instrument_name": inst, "timeframe": "1D", "count": 300})
    rows = _get(CDC_CANDLES + "?" + q).get("result", {}).get("data", [])
    cs = sorted((int(r["t"]), float(r["o"]), float(r["h"]), float(r["l"]), float(r["c"])) for r in rows)
    return cs[:-1] if cs else cs                 # последняя свеча незакрыта


def cmd_gridscan(cfg, state, a):
    top = int(a[0]) if a and a[0].isdigit() else 100
    if a and a[0] == "last" and state.get("gridscan"):
        return state["gridscan"]["text"]
    send(cfg, "\U0001F50E Считаю грид по топ-" + str(top) + " монет за ~300 дней, 2–3 минуты…")
    try:
        uni = grid_universe(top)
    except Exception as e:
        return "Не смог получить список монет: " + str(e)[:150]
    scored, skipped = [], 0
    for base, inst, vv in uni:
        try:
            cs = _daily300(inst)
        except Exception:
            cs = []
        time.sleep(0.15)
        if len(cs) < 120:
            skipped += 1
            continue
        s = grid_score(cs)
        if s:
            s.update({"sym": base, "vol": vv, "days": len(cs)})
            scored.append(s)
    text = grid_report(scored, len(uni), skipped)
    state["gridscan"] = {"t": datetime.now(timezone.utc).isoformat(timespec="seconds"), "text": text,
                         "top": [{k: v for k, v in s.items() if k != "cur"} | {"cur": s["cur"]} for s in
                                 sorted(scored, key=lambda x: -x["score"])[:20]]}
    save_json(STATE_FILE, state)
    return text


def grid_report(scored, total, skipped):
    if not scored:
        return "Не хватило истории цен ни по одной монете"
    good = sorted(scored, key=lambda x: -x["score"])
    out = ["\U0001F4CA <b>ГРИД: лучшие монеты</b> (проверено " + str(len(scored)) + " из " + str(total) +
           ", ~300 дней, коридор по 30 дням → торгуем следующие 30; BingX 0.1%, шаг ~2.5%)",
           "Цифры — % к вложенному за 30 дней, медиана по всем периодам:",
           "<code>монета  сетка  итог  худший  в+  коридор</code>"]
    for s in good[:15]:
        out.append("<code>" + s["sym"].ljust(7)[:7] + " " + ("%+5.1f" % s["grid_med"]) + " " +
                   ("%+5.1f" % s["tot_med"]) + " " + ("%+6.0f" % s["tot_worst"]) + " " +
                   ("%3.0f%%" % s["win"]) + " " + ("%3.0f%%" % s["in_med"]) + "</code>")
    out.append("\n<b>Коридоры на сейчас (топ-5):</b>")
    for s in good[:5]:
        c = s["cur"]
        if c:
            out.append("• " + s["sym"] + " $" + fmt(s["price"]) + ": " + fmt(_sig(c[0])) + "–" + fmt(_sig(c[1])) +
                       ", " + str(c[2]) + " сеток" +
                       (" ⚠️ цена вне коридора — ждать возврата" if not (c[0] <= s["price"] <= c[1]) else
                        " ⚠️ сейчас трендит" if s["er"] > 0.35 else " ✅"))
    worst = sorted(scored, key=lambda x: x["score"])[:5]
    out.append("\nХуже всех для грида: " + ", ".join(s["sym"] for s in worst))
    out.append("\nсетка — заработок на колебаниях; итог — с учётом цены монеты; худший — самый плохой месяц; "
               "в+ — доля месяцев в плюс; коридор — % времени цена внутри. По дневным свечам: реальный "
               "заработок сетки обычно в 1.5–3 раза выше, итог зависит от цены так же. Повторить: /gridscan, "
               "прошлый результат: /gridscan last")
    return "\n".join(out)


# ---------- v10.5: цена покупки и результат ----------
PNL_START = "2026-09-21"          # старт плана: всё, что было до него, оцениваем по цене этого дня
# Сверки кошелька (скрины SafePal), по ним видно, в какой промежуток пришла монета без скрина сделки
COST_CP = [
    ("2026-09-26T08:45", {"ONDO": 2952.2158, "ETH": 0.5947136, "ARB": 3766.6829, "LINK": 59.087274,
                          "APE": 3197.8505, "PEPE": 55820110.218, "ENA": 0.9912338, "TWT": 0.0912027}),
    ("2026-10-07T13:45", {"ONDO": 2952.2158, "ETH": 0.5947132, "LINK": 102.8023083, "PEPE": 221787182.9,
                          "MNT": 1557.404137, "AAVE": 4.74408212, "ARB": 3766.6829, "LTC": 7.06772725,
                          "APE": 3197.8505, "1INCH": 4776.281217, "ENA": 0.9912338, "TWT": 0.0912027}),
    ("2026-10-11T11:45", {"ETH": 0.5932316, "ONDO": 2952.2158, "LINK": 102.8023, "PEPE": 221692674.2,
                          "MNT": 1559.0149, "AAVE": 4.7440821, "HPOS": 52382.14, "ARB": 3766.6829,
                          "APT": 657.72668, "APE": 3197.8505, "UNI": 63.847289, "TWT": 917.6575,
                          "1INCH": 4780.5143, "LTC": 7.0874898, "ENA": 0.9912338}),
]


def _cp_windows(now_iso=None):
    """Промежутки между сверками + от последней до сейчас."""
    pts = [c[0] for c in COST_CP] + [now_iso or datetime.now(timezone.utc).isoformat(timespec="minutes")]
    return [(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]


def _cp_qty(i, sym, h):
    return float(COST_CP[i][1].get(sym, 0.0)) if i < len(COST_CP) else float(h.get(sym, 0) or 0)


def cost_window_prices(cfg, state, syms):
    """Средняя дневная цена закрытия монеты в каждом промежутке между сверками (кэш)."""
    cache = state.setdefault("cost_win", {})
    out = {}
    wins = _cp_windows()
    for s in syms:
        if s in STABLES:
            continue
        need = [w for w in wins if (s + "|" + w[0][:10] + "|" + w[1][:10]) not in cache]
        if need:
            try:
                cs = fetch_daily(s, 120)
            except Exception as e:
                cs = []
                print("[cost] win", s, e, flush=True)
            for a, b in need:
                ta = int(datetime.strptime(a[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)
                tb = int(datetime.strptime(b[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)
                xs = [float(c["c"]) for c in cs if ta <= int(c["t"]) <= tb]
                if xs:
                    cache[s + "|" + a[:10] + "|" + b[:10]] = sum(xs) / len(xs)
        for a, b in wins:
            k = s + "|" + a[:10] + "|" + b[:10]
            if k in cache:
                out.setdefault(s, {})[(a, b)] = cache[k]
    return out


def ledger_adj(cfg, sym, dq, why):
    """Любое изменение остатка без сделки (скрин портфеля, /qty) — с ценой и датой."""
    sym = sym.upper()
    if sym in STABLES or not dq:
        return
    p = _price_of(cfg, _last_prices or {}, sym)
    cfg.setdefault("ledger_adj", []).append({"t": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                             "sym": sym, "dq": round(float(dq), 10), "px": p, "why": why})
    cfg["ledger_adj"] = cfg["ledger_adj"][-500:]


def _usd_leg(e, side):
    """Сумма сделки в $: по стейблу, иначе из поля usd."""
    if side == "buy" and e.get("sym") in STABLES:
        return float(e.get("qty") or 0)
    if side == "sell" and e.get("got_sym") in STABLES:
        return float(e.get("got_qty") or 0)
    return float(e.get("usd") or 0) or None


def cost_book(cfg, state, base_px, start=None, win_px=None, now_iso=None):
    """Себестоимость по каждой монете методом средней цены.
    base_px: {SYM: цена на дату старта}. Возвращает {SYM: {...}}."""
    start = start or cfg.get("pnl_start", PNL_START)
    h = cfg.get("holdings", {})
    man = cfg.get("cost_manual", {})
    ev = {}
    for e in state.get("journal", []):
        if str(e.get("t", ""))[:10] < start or not (e.get("qty") and e.get("got_qty")):
            continue
        if e.get("got_sym") and e["got_sym"] not in STABLES:
            ev.setdefault(e["got_sym"], []).append((e["t"], "buy", float(e["got_qty"]), _usd_leg(e, "buy")))
        if e.get("sym") and e["sym"] not in STABLES:
            ev.setdefault(e["sym"], []).append((e["t"], "sell", float(e["qty"]), _usd_leg(e, "sell")))
    for a in cfg.get("ledger_adj", []):
        if str(a.get("t", ""))[:10] >= start:
            ev.setdefault(a["sym"], []).append((a["t"], "adj", float(a["dq"]), a.get("px")))
    if cfg.get("cost_cp", True) and start <= COST_CP[0][0][:10]:
        wins = _cp_windows(now_iso)
        for sym in set(list(h) + [k for c in COST_CP for k in c[1]]):
            if sym in STABLES:
                continue
            for i, (wa, wb) in enumerate(wins):
                q0, q1 = _cp_qty(i, sym, h), _cp_qty(i + 1, sym, h)
                known = sum((x[2] if x[1] in ("buy", "adj") else -x[2]) for x in ev.get(sym, [])
                            if wa < x[0] <= wb)
                inc = (q1 - q0) - known
                if abs(inc) <= max(1e-9, max(q0, q1) * 1e-4):
                    continue
                px = ((win_px or {}).get(sym) or {}).get((wa, wb))
                ev.setdefault(sym, []).append((wa[:10] + "T23:59:00", "adj", inc, px))
    out = {}
    for sym in set(list(h) + list(ev)):
        if sym in STABLES:
            continue
        q_now = float(h.get(sym, 0) or 0)
        evs = sorted(ev.get(sym, []))
        explained = sum(x[2] if x[1] in ("buy",) else -x[2] if x[1] == "sell" else x[2] for x in evs)
        base_q = q_now - explained
        warn = []
        if base_q < -1e-9 * max(1, q_now) and abs(base_q) > q_now * 0.01:
            warn.append("журнал не сходится с остатком")
        base_q = max(0.0, base_q)
        if base_q <= max(1e-9, q_now * 1e-6):      # погрешность округлений
            base_q = 0.0
        bp = base_px.get(sym)
        est = base_q > 0
        if base_q > 0 and not bp:
            warn.append("нет цены на старт")
        pos, cost, realized, bought, sold_usd = base_q, base_q * (bp or 0), 0.0, 0.0, 0.0
        for t, kind, q, usd in evs:
            if kind == "buy":
                usd = usd if usd else q * (bp or 0)
                pos += q
                cost += usd
                bought += usd
            elif kind == "sell":
                avg = cost / pos if pos > 0 else 0
                q = min(q, pos)
                if usd:
                    realized += usd - avg * q
                    sold_usd += usd
                pos -= q
                cost -= avg * q
            else:                                  # корректировка без сделки — по рынку в тот день
                if q > 0:
                    if not (usd or bp):
                        warn.append("нет цены пополнения")
                    pos += q
                    cost += q * (usd or bp or 0)
                    est = True
                else:
                    avg = cost / pos if pos > 0 else 0
                    q = min(-q, pos)
                    pos -= q
                    cost -= avg * q
        if sym in man and q_now > 0:
            cost, est = float(man[sym]) * q_now, False
            pos = q_now
        out[sym] = {"qty": q_now, "cost": cost if q_now > 0 else 0.0, "avg": (cost / pos) if pos > 0 else None,
                    "realized": round(realized, 2), "bought": round(bought, 2), "sold": round(sold_usd, 2),
                    "base_q": base_q, "est": est and sym not in man, "manual": sym in man, "warn": warn}
    return out


def cost_base_prices(cfg, state, syms, start=None):
    """Цены закрытия на дату старта (кэш в state)."""
    start = start or cfg.get("pnl_start", PNL_START)
    cache = state.setdefault("cost_base", {})
    if cache.get("_start") != start:
        cache.clear()
        cache["_start"] = start
    t0 = int(datetime.strptime(start, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)
    days = max(40, int((time.time() * 1000 - t0) / 86400000) + 10)
    for s in syms:
        if s in cache or s in STABLES:
            continue
        try:
            cs = fetch_daily(s, min(days, 300))
            row = next((c for c in cs if int(c["t"]) >= t0), None)
            if row:
                cache[s] = float(row["c"])
        except Exception as e:
            print("[cost] base", s, e, flush=True)
    return {k: v for k, v in cache.items() if not k.startswith("_")}


def cmd_cost(cfg, state, a):
    if len(a) == 2:
        sym = _up(a[0])
        try:
            px = float(a[1].replace(",", "."))
        except ValueError:
            return "Формат: /cost MNT 1.10 — средняя цена покупки всей позиции"
        if px <= 0:
            cfg.setdefault("cost_manual", {}).pop(sym, None)
            save_json(CONFIG_FILE, cfg)
            return sym + ": ручная цена убрана, считаю по журналу"
        cfg.setdefault("cost_manual", {})[sym] = px
        save_json(CONFIG_FILE, cfg)
        return sym + ": средняя цена покупки $" + fmt(px) + " записана. Результат: /pnl"
    if len(a) == 1 and re.match(r"\d{4}-\d{2}-\d{2}$", a[0]):
        cfg["pnl_start"] = a[0]
        save_json(CONFIG_FILE, cfg)
        return "Старт учёта: " + a[0] + ". Результат: /pnl"
    return ("Цена покупки:\n/cost SYM ЦЕНА — средняя цена всей позиции (если знаешь точно)\n"
            "/cost SYM 0 — убрать ручную цену\n/cost 2026-09-21 — дата старта учёта\n"
            "Без ручной цены: покупки — по журналу, остальное — по цене на дату старта. Смотреть: /pnl")


def cmd_pnl(cfg, state, prices):
    h = cfg.get("holdings", {})
    start = cfg.get("pnl_start", PNL_START)
    syms = [s for s in h if s not in STABLES] + ["BTC"]
    bp = cost_base_prices(cfg, state, syms, start)
    wp = cost_window_prices(cfg, state, [s for s in set(syms + [k for c in COST_CP for k in c[1]]) if s != "BTC"])
    save_json(STATE_FILE, state)
    book = cost_book(cfg, state, bp, start, wp)
    rows, tc, tv, tr = [], 0.0, 0.0, 0.0
    for sym, b in book.items():
        p = _price_of(cfg, prices, sym)
        tr += b["realized"]
        if not p or b["qty"] <= 0:
            continue
        v = b["qty"] * p
        if v < 1:
            continue
        tc += b["cost"]
        tv += v
        rows.append((v - b["cost"], sym, b, p, v))
    rows.sort(key=lambda r: -r[0])
    out = ["\U0001F4B0 <b>РЕЗУЛЬТАТ с " + start[8:10] + "." + start[5:7] + "</b> (старт учёта)"]
    pnl = tv - tc
    out.append("Вложено в монеты: $" + str(round(tc)) + " → сейчас $" + str(round(tv)) +
               " | <b>" + ("+" if pnl >= 0 else "") + str(round(pnl)) + "$ (" +
               _pct(pnl / tc * 100 if tc else 0) + ")</b>")
    if tr:
        out.append("Зафиксировано продажами: " + ("+" if tr >= 0 else "") + str(round(tr)) + "$")
    bb, bn = bp.get("BTC"), _price_of(cfg, prices, "BTC")
    if bb and bn:
        out.append("Для сравнения BTC за то же время: " + _pct((bn / bb - 1) * 100))
    out.append("")
    est = []
    for d, sym, b, p, v in rows:
        mark = "" if b["manual"] else ("*" if b["est"] else "")
        if b["est"]:
            est.append(sym)
        out.append(("🟢 " if d >= 0 else "🔴 ") + sym + ": вход $" + fmt(_sig(b["avg"])) + mark +
                   " → $" + fmt(p) + " | " + ("+" if d >= 0 else "") + str(round(d)) + "$ (" +
                   _pct((p / b["avg"] - 1) * 100 if b["avg"] else 0) + ")" +
                   (" ⚠️ " + ", ".join(b["warn"]) if b["warn"] else ""))
    if est:
        out.append("\n* цена входа частично оценочная: то, что было до бота, — по цене на " + start[8:10] + "." +
                   start[5:7] + "; покупки без скрина сделки — по средней цене в промежутке между сверками "
                   "кошелька (26.09, 07.10, 11.10). Если знаешь точную среднюю — /cost " + est[0] + " ЦЕНА")
    out.append("Покупки со скринов — по фактической сумме в USDT. Дата старта: /cost ГГГГ-ММ-ДД")
    return "\n".join(out)



# ---------- v10.9: две части портфеля (ММ и своя) ----------
MM_SYMS = ["HYPE", "LINK", "AAVE", "ONDO", "SOL", "LDO", "SUI", "MNT", "TWT", "APT"]
OWN_BUY = {"TAO": 1000, "STRK": 500, "PLUME": 500, "UNI": 1000}
OWN_HOLD = ["ETH", "PEPE", "HPOS", "ARB", "APE", "1INCH", "LTC"]
MM_REF_DEFAULT = {"updated":"2026-10-15","name":"ТОП-10 монет ММ","owner":"Н. Александров","coins":{"HYPE":{"qty":246.85,"invested":9999.89,"since":"2025-11-03","levels":[]},"LINK":{"qty":623.83,"invested":9999.99,"since":"2025-11-03","levels":[[43.68,5],[66.53,15],[90.724,30],[110.742,25],[140.126,10],[177.457,10],[211.91,5]]},"AAVE":{"qty":47.08,"invested":10000.73,"since":"2025-11-03","levels":[[737.2,5],[1132,5],[1538,15],[1957,30],[2315,20],[2761,15],[3635,5],[4469,5]]},"ONDO":{"qty":15465.51,"invested":9999.99,"since":"2025-11-03","levels":[[1.31117,5],[1.78919,7],[2.40969,13],[3.32412,30],[5.24971,25],[6.5,10],[8.20697,10]]},"SOL":{"qty":57.0,"invested":9999.51,"since":"2025-11-03","levels":[[190.4,10],[294.3,10],[340,30],[442.7,15],[622.1,15],[708.01,10],[814.6,10]]},"LDO":{"qty":12354.83,"invested":9999.99,"since":"2025-11-03","levels":[[1.4,7],[1.725,13],[2.7,5],[3.2,5],[4.3,10],[5.7,15],[7.3,15],[9,20],[10,10]]},"SUI":{"qty":4587.16,"invested":10000.0,"since":"2025-11-03","levels":[[3.017,5],[5.555,10],[8.6702,30],[10.1635,15],[11.9472,15],[13.52,15],[15.2243,10]]},"MNT":{"qty":7751.94,"invested":10000.0,"since":"2025-11-03","levels":[[1.42062,5],[2.3,5],[4.7,15],[7.27615,25],[8.63018,25],[10.07116,10],[12.14108,10],[18,5]]},"TWT":{"qty":8264.46,"invested":9999.99,"since":"2025-11-03","levels":[[2.63056,5],[9.8254,30],[13.34471,30],[18.61357,30],[22.12995,5]]},"APT":{"qty":3225.81,"invested":10000.01,"since":"2025-11-03","levels":[[4.1486,5],[6.2,7],[7.6,10],[11.4,25],[17,5],[21,15],[29,15],[34,15],[39,3]]}}}
SLEEVE_NAME = {"mm": "Часть ММ", "own": "Algrtm"}


def sleeve_of(cfg, sym):
    return (cfg.get("sleeves") or {}).get(sym.upper())


def is_hold(cfg, sym):
    return sym.upper() in (cfg.get("hold") or [])


def mm_ref(cfg):
    return cfg.get("mm_ref") or MM_REF_DEFAULT


def parse_mm_html(raw):
    """Трекер Никиты (portfolio-tracker-*.html) → {updated, name, owner, coins{SYM: qty, invested, levels}}.
    Берём только JSON-блок между /*PUBLIC_START*/ и /*PUBLIC_END*/ — код страницы не исполняется."""
    s = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else raw
    a = s.find("/*PUBLIC_START*/")
    b = s.find("/*PUBLIC_END*/")
    if a < 0 or b < 0 or b <= a:
        raise ValueError("в файле нет блока портфеля ММ")
    d = json.loads(s[a + len("/*PUBLIC_START*/"):b].strip().rstrip(";"))
    coins = {}
    for c in d.get("coins", []):
        t = str(c.get("t", "")).upper()
        q, inv = float(c.get("qty") or 0), float(c.get("invested") or 0)
        if not t or q <= 0 or inv <= 0:
            continue
        lv = []
        for x in c.get("levels") or []:
            try:
                lv.append([float(x[0]), float(x[1])])
            except Exception:
                pass
        coins[t] = {"qty": q, "invested": inv, "since": c.get("since"), "levels": lv}
    if len(coins) < 3:
        raise ValueError("слишком мало монет (" + str(len(coins)) + ")")
    return {"updated": d.get("updated"), "name": d.get("name"), "owner": d.get("owner"), "coins": coins}


def apply_mm_html(cfg, raw):
    try:
        new = parse_mm_html(raw)
    except Exception as e:
        return "❌ Трекер ММ не принят: " + str(e)[:150]
    old = mm_ref(cfg)
    oc, nc = set(old.get("coins", {})), set(new["coins"])
    cfg["mm_ref"] = new
    save_json(CONFIG_FILE, cfg)
    tr = ""
    try:
        txt = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else raw
        data, err = build_tracker(cfg, {}, {}, "mm", tpl=txt)
        if err and "изменился" in err:
            tr = "\n⚠️ Наш трекер не собрать: " + err
        else:
            TRACKER_FILE.write_text(txt, encoding="utf-8")
            tr = "\nШаблон трекера сохранён — присылаю наши файлы (и буду присылать после изменений). /tracker"
    except Exception as e:
        tr = "\n⚠️ Шаблон трекера не сохранён: " + str(e)[:100]
    out = ["✅ Портфель ММ обновлён: " + str(new.get("name") or "") + " от " + str(new.get("updated")),
           "Монет: " + str(len(nc))]
    if nc - oc:
        out.append("\U0001F195 ММ добавил: " + ", ".join(sorted(nc - oc)) +
                   " — в нашу часть ММ сам не добавляю. Добавить: /target SYM 1000")
    if oc - nc:
        out.append("➖ ММ убрал: " + ", ".join(sorted(oc - nc)) + " — реши, что делать с нашей позицией")
    ch = [s for s in nc & oc if new["coins"][s].get("levels") != old["coins"][s].get("levels")]
    if ch:
        out.append("Изменились уровни фиксации: " + ", ".join(sorted(ch)))
    out.append("Сравнение: /mm" + tr)
    return "\n".join(out)


def sleeve_cash(cfg, prices):
    """Сколько USDT нужно каждой части до целей (без замороженных) и что остаётся резервом."""
    tg = cfg.get("targets_usd", TARGETS_USD)
    need = {"mm": 0.0, "own": 0.0}
    for sym, t in tg.items():
        sl = sleeve_of(cfg, sym)
        if sl not in need or is_hold(cfg, sym):
            continue
        p = _price_of(cfg, prices, sym)
        have = float(cfg.get("holdings", {}).get(sym, 0) or 0) * (p or 0)
        need[sl] += max(0.0, float(t) - have)
    usdt = float(cfg.get("holdings", {}).get("USDT", 0) or 0)
    return need, usdt - need["mm"] - need["own"], usdt


def check_mm_tp(cfg, state, prices):
    """Цена дошла до уровня фиксации ММ → сообщение (один раз на уровень)."""
    fired = state.setdefault("mm_tp", {})
    out = []
    for sym, c in mm_ref(cfg).get("coins", {}).items():
        p = _price_of(cfg, prices, sym)
        if not p:
            continue
        q = float(cfg.get("holdings", {}).get(sym, 0) or 0)
        for lv, pct in c.get("levels", []):
            key = sym + ":" + fmt(lv)
            if p >= lv and key not in fired:
                fired[key] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                out.append("\U0001F3AF <b>" + sym + "</b> $" + fmt(p) + " — уровень фиксации ММ $" + fmt(lv) +
                           ": ММ продаёт " + fmt(pct) + "% позиции" +
                           (("\nУ нас это ≈ " + fmt(_sig(q * pct / 100, 4)) + " " + sym + " ≈ $" +
                             str(round(q * pct / 100 * p))) if q > 0 else "") +
                           "\nПосле сделки: /sold " + sym + " " + fmt(pct) + " " + fmt(_sig(p)))
    return out


def cmd_mm(cfg, state, prices):
    import html as _h
    ref = mm_ref(cfg)
    try:
        bk = cost_book(cfg, state, {k: v for k, v in (state.get("cost_base") or {}).items()
                                    if not k.startswith("_")})
    except Exception:
        bk = {}
    tb = ["Актив" + "Наш".rjust(7) + "ММ".rjust(7) + "Разн%".rjust(6) + "P&L% ".rjust(7), "-" * 32]
    our_inv = our_now = mm_inv = mm_now = 0.0
    miss = []
    for sym in MM_SYMS:
        c = ref.get("coins", {}).get(sym)
        p = _price_of(cfg, prices, sym)
        q = float(cfg.get("holdings", {}).get(sym, 0) or 0)
        b = bk.get(sym) or {}
        me = c["invested"] / c["qty"] if c else None
        if c and p:
            mm_inv += c["invested"]
            mm_now += c["qty"] * p
        if q * (p or 0) < 1:
            miss.append(sym)
        avg = b.get("avg") if q * (p or 0) >= 1 else None
        if avg and p:
            our_inv += avg * q
            our_now += q * p
        d = (avg / me - 1) * 100 if (avg and me) else None
        pl = (p / avg - 1) * 100 if (avg and p) else None
        tb.append(sym[:5].ljust(5) + _p6(avg).rjust(7) + _p6(me).rjust(7) +
                  ("—" if d is None else str(int(round(d)))).rjust(6) +
                  _tcell(pl, 7, bool(b.get("est")) and pl is not None))
    out = ["\U0001F4CA <b>Часть ММ против портфеля ММ</b> (" + str(ref.get("name") or "ТОП-10") +
           ", данные от " + str(ref.get("updated")) + ")",
           "<pre>" + _h.escape("\n".join(tb)) + "</pre>",
           "Наш, ММ — средняя цена входа; Разн% — насколько мы купили дешевле (−) или дороже (+) ММ"]
    if our_inv:
        out.append("Мы: вложено $" + str(round(our_inv)) + " → $" + str(round(our_now)) + " (" +
                   _pct((our_now / our_inv - 1) * 100) + ")")
    if mm_inv:
        out.append("ММ: вложено $" + str(round(mm_inv)) + " → $" + str(round(mm_now)) + " (" +
                   _pct((mm_now / mm_inv - 1) * 100) + ") — по сегодняшним ценам")
    if miss:
        out.append("Ещё не купили: " + ", ".join(miss))
    need, res, usdt = sleeve_cash(cfg, prices)
    out.append("До целей части ММ нужно ~$" + str(round(need["mm"])) + " USDT")
    nxt = []
    for sym in MM_SYMS:
        c = ref.get("coins", {}).get(sym) or {}
        p = _price_of(cfg, prices, sym)
        lv = [x for x in c.get("levels", []) if p and x[0] > p]
        if lv:
            nxt.append(sym + " $" + fmt(lv[0][0]) + " (" + fmt(lv[0][1]) + "%, " +
                       _pct((lv[0][0] / p - 1) * 100) + ")")
    if nxt:
        out.append("\nБлижайшие уровни фиксации ММ: " + "; ".join(nxt))
    out.append("Обновить данные ММ: пришли боту файл трекера Никиты (.html)")
    return "\n".join(out)


def migrate_109(cfg, state, prices):
    """Делим портфель: часть ММ (10 монет по $1000) и своя (TAO/STRK/PLUME набираем, UNI на откатах, остальное держим)."""
    if state.get("migrated_109") or not state.get("migrated_106"):
        return None
    for sym in ("SOL", "LDO", "SUI", "HYPE", "TAO", "STRK", "PLUME"):
        if not find_coin(cfg, sym):
            cfg["coins"].append({"symbol": sym, "coingecko_id": CG_IDS[sym], "levels": []})
    need = [CG_IDS[s] for s in MM_SYMS + list(OWN_BUY) + OWN_HOLD if CG_IDS[s] not in prices]
    if need:
        try:
            prices = dict(prices, **fetch_prices(need))
        except Exception as e:
            print("[mig109]", e, flush=True)
    tries = state.get("mig109_tries", 0) + 1
    state["mig109_tries"] = tries
    nop = [s for s in MM_SYMS + list(OWN_BUY) + OWN_HOLD if not _price_of(cfg, prices, s)]
    if nop and tries < 5:
        save_json(CONFIG_FILE, cfg)
        save_json(STATE_FILE, state)
        return None
    sl = cfg.setdefault("sleeves", {})
    for s in MM_SYMS:
        sl[s] = "mm"
    for s in list(OWN_BUY) + OWN_HOLD:
        sl[s] = "own"
    cfg["hold"] = list(OWN_HOLD)
    cfg.setdefault("mm_ref", MM_REF_DEFAULT)
    tg = cfg.setdefault("targets_usd", dict(TARGETS_USD))
    for s in ("ENA", "BTC"):
        tg.pop(s, None)
        cfg.get("ladders", {}).pop(s, None)
    lines = []
    for s in MM_SYMS:
        lines.append(set_target(cfg, state, prices, s, 1000))
    for s, usd in OWN_BUY.items():
        lines.append(set_target(cfg, state, prices, s, usd))
    for s in OWN_HOLD:
        p = _price_of(cfg, prices, s)
        q = float(cfg.get("holdings", {}).get(s, 0) or 0)
        if p and q:
            tg[s] = int(round(q * p))
        lad = cfg.get("ladders", {}).get(s)
        if lad:
            lad["paused"] = True
            lad["auto_paused"] = False
    save_json(CONFIG_FILE, cfg)
    state["migrated_109"] = True
    save_json(STATE_FILE, state)
    need_, res, usdt = sleeve_cash(cfg, prices)
    return ("\U0001F4C2 <b>v10.9: портфель разделён на две части</b>\n"
            "<b>Часть ММ</b> — 10 монет по $1 000: " + ", ".join(MM_SYMS) + "\n"
            "<b>Algrtm</b> (своя часть) — набираем TAO $1000, STRK $500, PLUME $500, UNI до $1000 (только на откатах); "
            "держим без докупок: " + ", ".join(OWN_HOLD) + "\n"
            "Убраны из плана: ENA, BTC\n\n"
            "Лестницы:\n• " + "\n• ".join(lines) + "\n\n"
            "USDT $" + str(round(usdt)) + ": на часть ММ ~$" + str(round(need_["mm"])) +
            ", на Algrtm ~$" + str(round(need_["own"])) + ", резерв ~$" + str(round(res)) + "\n"
            "Новое: /mm — сравнение с портфелем ММ и их уровни фиксации; бот напишет, когда цена дойдёт "
            "до уровня, на котором ММ продаёт часть. Трекер Никиты обновился — просто перешли боту его .html\n\n"
            "Посмотреть: /portfolio (теперь по частям) и /mm")



# ---------- v10.11: наш трекер на движке трекера Никиты ----------
TRACKER_FILE = BASE / "mm_tracker.html"
_TR_KEY = "LS_MY='fix-my-v2'"
_TR_DEF = "{name:'Мой портфель',ui:Object.assign({},UI_DEF),coins:[]}"
_TR_MODE = "var mode='nikita',state=states.nikita;"
_TR_NAMES = {"mm": "ММ", "own": "Algrtm"}


def tracker_title(cfg, sleeve):
    return (cfg.get("tracker_name") or "OIS Трекер") + " · " + _TR_NAMES.get(sleeve, sleeve)


def tg_send_document(cfg, filename, data, caption=""):
    """Отправить файл в чат (multipart/form-data)."""
    import uuid as _uuid
    tok = cfg["telegram"]["bot_token"]
    b = "----ois" + _uuid.uuid4().hex
    parts = []
    for k, v in (("chat_id", str(cfg["telegram"]["chat_id"])), ("caption", caption[:1000])):
        parts.append(("--" + b + "\r\nContent-Disposition: form-data; name=\"" + k + "\"\r\n\r\n" + v + "\r\n").encode())
    parts.append(("--" + b + "\r\nContent-Disposition: form-data; name=\"document\"; filename=\"" + filename +
                  "\"\r\nContent-Type: text/html\r\n\r\n").encode() + data + b"\r\n")
    parts.append(("--" + b + "--\r\n").encode())
    req = urllib.request.Request("https://api.telegram.org/bot" + tok + "/sendDocument", data=b"".join(parts),
                                 headers={"Content-Type": "multipart/form-data; boundary=" + b})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode()).get("ok")
    except Exception as e:
        print("[!] sendDocument", e, flush=True)
        return False


def tracker_coins(cfg, state, prices, sleeve):
    """Монеты части в формате трекера: qty, invested (по нашей цене входа), уровни ММ."""
    try:
        bk = cost_book(cfg, state, {k: v for k, v in (state.get("cost_base") or {}).items()
                                    if not k.startswith("_")})
    except Exception:
        bk = {}
    ref = mm_ref(cfg).get("coins", {})
    since = int(datetime(2026, 9, 21, tzinfo=timezone.utc).timestamp() * 1000)
    now_ms = int(time.time() * 1000)
    try:
        mkt = fetch_market(cfg, state) or {}
    except Exception:
        mkt = {}
    out, n = [], 0
    for sym, q in sorted(cfg.get("holdings", {}).items()):
        sym = sym.upper()
        q = float(q or 0)
        if sleeve_of(cfg, sym) != sleeve or q <= 0:
            continue
        p = _price_of(cfg, prices, sym)
        avg = (bk.get(sym) or {}).get("avg") or p
        if not avg or q * (p or avg) < 1:
            continue
        lv = []
        for price, share in (ref.get(sym) or {}).get("levels", []):
            n += 1
            lv.append({"id": "o" + str(n), "price": float(price), "share": float(share)})
        # v10.12: цена бота (CoinGecko) — видна сразу; где биржи трекера монету не знают (HPOS), она и остаётся
        c24 = (mkt.get(CG_IDS.get(sym), {}) or {}).get("c24")
        last = {"p": float(p), "ch": float(c24 or 0), "ts": now_ms} if p else None
        out.append({"t": sym, "qty": q, "invested": round(avg * q, 2), "since": since,
                    "src": None, "last": last, "levels": lv})
    return out


def build_tracker(cfg, state, prices, sleeve, tpl=None):
    """HTML трекера Никиты с нашей частью во вкладке «Мой портфель». (bytes, ошибка)."""
    if tpl is None:
        if not TRACKER_FILE.exists():
            return None, "нет шаблона"
        tpl = TRACKER_FILE.read_text(encoding="utf-8", errors="replace")
    for k in (_TR_KEY, _TR_DEF, _TR_MODE):
        if tpl.count(k) != 1:
            return None, "трекер Никиты изменился — не нашёл место для вставки данных"
    coins = tracker_coins(cfg, state, prices, sleeve)
    if not coins:
        return None, "в части " + _TR_NAMES.get(sleeve, sleeve) + " нет монет"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M")
    my = json.dumps({"name": tracker_title(cfg, sleeve), "coins": coins}, ensure_ascii=False)
    my = my[:-1] + ",\"ui\":Object.assign({},UI_DEF)}"        # ui берём из страницы
    html = tpl.replace(_TR_KEY, "LS_MY='ois-" + sleeve + "-" + stamp + "'")
    html = html.replace(_TR_DEF, my)
    html = html.replace(_TR_MODE, _TR_MODE + "if(!location.hash){try{history.replaceState(null,'','#my')}"
                                  "catch(e){location.hash='my'}}"
                                  "try{Object.keys(localStorage).forEach(function(k){if(k.indexOf('ois-" + sleeve +
                                  "-')===0&&k!==LS_MY)localStorage.removeItem(k)})}catch(e){}")
    html = re.sub(r"<title>[^<]*</title>", lambda m_: "<title>" + tracker_title(cfg, sleeve) + "</title>", html, 1)
    return html.encode("utf-8"), None


def tracker_text(cfg, state, prices, sleeve):
    """Запасной вариант: строки «ТИКЕР КОЛ-ВО ЦЕНА» для кнопки «Импорт» в трекере."""
    return "\n".join(c["t"] + " " + fmt(_sig(c["qty"], 8)) + " " + fmt(_sig(c["invested"] / c["qty"], 5))
                     for c in tracker_coins(cfg, state, prices, sleeve))


def send_trackers(cfg, state, prices, why=""):
    sent, errs = [], []
    for sl in ("mm", "own"):
        data, err = build_tracker(cfg, state, prices, sl)
        if err:
            errs.append(_TR_NAMES[sl] + ": " + err)
            continue
        name = ("tracker-mm.html" if sl == "mm" else "tracker-algrtm.html")
        if tg_send_document(cfg, name, data, "\U0001F4C8 " + tracker_title(cfg, sl) + (" — " + why if why else "") +
                            ". Открой файл: вкладка «Мой портфель» — наша часть, «Публичный портфель ММ» — портфель Никиты."):
            sent.append(name)
        else:
            errs.append(name + ": не отправился")
    state["tracker_sent"] = tracker_key(cfg, state)
    state.pop("tracker_pend", None)
    save_json(STATE_FILE, state)
    return sent, errs


def tracker_key(cfg, state):
    h = {s: cfg.get("holdings", {}).get(s) for s in sorted(cfg.get("sleeves") or {})}
    raw = json.dumps([h, cfg.get("cost_manual"), len(state.get("journal", [])), len(cfg.get("ledger_adj", [])),
                      mm_ref(cfg).get("updated"), cfg.get("sleeves")], sort_keys=True, default=str)
    return _hashlib.sha1(raw.encode()).hexdigest()[:16]


def tracker_tick(cfg, state, prices, now_ts=None):
    """Остатки изменились и 10 минут не менялись → прислать свежие файлы трекера."""
    if not TRACKER_FILE.exists() or not cfg.get("sleeves"):
        return False
    now_ts = now_ts or time.time()
    k = tracker_key(cfg, state)
    if k == state.get("tracker_sent"):
        state.pop("tracker_pend", None)
        return False
    pend = state.get("tracker_pend") or {}
    if pend.get("k") != k:
        state["tracker_pend"] = {"k": k, "ts": now_ts}
        return False
    if now_ts - float(pend.get("ts", now_ts)) < 600:
        return False
    sent, errs = send_trackers(cfg, state, prices, "обновлён после изменения остатков")
    if errs:
        send(cfg, "\u26A0\uFE0F Трекер: " + "; ".join(errs))
    return bool(sent)


def cmd_tracker(cfg, state, prices, a=None):
    a = a or []
    if not TRACKER_FILE.exists():
        return ("Перешли боту один раз файл трекера Никиты (portfolio-tracker-…html) — после этого по кнопке "
                "«Трекер» буду присылать наши страницы.\n\nПока — текст для кнопки «Импорт» "
                "во вкладке «Мой портфель» (часть ММ):\n<pre>" + tracker_text(cfg, state, prices, "mm") + "</pre>")
    if a and a[0].lower() in ("name", "имя") and len(a) > 1:
        cfg["tracker_name"] = " ".join(a[1:])[:40]
        save_json(CONFIG_FILE, cfg)
    sent, errs = send_trackers(cfg, state, prices)
    if sent and not errs:
        return None                      # файлы сами всё объясняют подписью
    return ("\u2705 Отправил: " + ", ".join(sent) if sent else "Файлы не собрались") + \
        (("\n\u26A0\uFE0F " + "; ".join(errs)) if errs else "")


def migrate_119(cfg, state, prices):
    """Чиним лестницы, где слом оказался выше Т2 (старый слом остался от прошлой лестницы)."""
    if state.get("migrated_119") or not state.get("migrated_109"):
        return None
    state["migrated_119"] = True
    fixed = []
    for sym, lad in (cfg.get("ladders") or {}).items():
        if is_hold(cfg, sym):
            continue
        pr = [float(x["price"]) for x in lad.get("steps", []) if x.get("price")]
        inv = float(lad.get("invalidate", 0) or 0)
        if pr and inv and inv >= min(pr) * 0.97:
            lad["invalidate"] = _sig(min(pr) * 0.94)
            if lad.get("auto_paused"):
                lad["paused"] = False
                lad["auto_paused"] = False
            fixed.append(sym + " $" + fmt(inv) + " → $" + fmt(lad["invalidate"]))
    save_json(CONFIG_FILE, cfg)
    save_json(STATE_FILE, state)
    if not fixed:
        return None
    return ("\U0001F527 <b>v10.19: поправил лестницы</b>\nСлом стоял выше Т2 — докупка на Т2 не случилась бы: " +
            "; ".join(fixed) + "\nМонеты «держим» больше не попадают в ежедневную проверку.")


def migrate_113(cfg, state, prices):
    if state.get("migrated_113") or not state.get("migrated_109"):
        return None
    state["migrated_113"] = True
    save_json(STATE_FILE, state)
    return ("\U0001F4C8 <b>v10.13: кнопка «Трекер»</b>\n"
            "Внизу появилась кнопка «\U0001F9ED Трекер» — присылает свежие страницы «" + tracker_title(cfg, "mm") +
            "» и «" + tracker_title(cfg, "own") + "». Переименовать: /tracker name НАЗВАНИЕ" +
            ("" if TRACKER_FILE.exists() else
             "\n\nЧтобы страницы собрались — перешли боту один раз файл трекера Никиты (.html)."))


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
              "(ETH ERC20 и ETH zkSync) СУММИРУЙ в одну запись. "
              "ИГНОРИРУЙ общий баланс вверху экрана («Баланс $19,437», «0.234 BTC», "
              "«Сегодня $-22.8») — это итог кошелька в пересчёте, НЕ монета. "
              "Монета — только строка списка с иконкой, тикером, ценой и количеством.\n"
              "Если не то и не другое: {\"ok\":false,\"reason\":\"...\"}. "
              "Подпись: " + caption)
    body = json.dumps({
        "model": cfg["anthropic"].get("model", "claude-sonnet-5"),
        "max_tokens": 1500,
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


def cmd_trails(cfg, state, prices):
    tr = state.get("trail", {})
    if not tr:
        return ("\U0001F6E1 Активных трейлингов нет.\n"
                "Поставить: /trail SYM (по ATR) или /trail SYM 15 (вручную)")
    out = ["\U0001F6E1 <b>Активные трейлинги</b>"]
    for sym in sorted(tr):
        v = tr[sym]
        stop = float(v["max"]) * (1 - float(v["pct"]) / 100)
        p = _price_of(cfg, prices, sym)
        line = (sym + ": -" + str(v["pct"]) + "% от пика $" + fmt(v["max"]) +
                " \u2192 стоп $" + fmt(stop))
        if p:
            line += "  (сейчас $" + fmt(p) + ", запас " + \
                    str(round((p / stop - 1) * 100, 1)) + "%)"
        if v.get("auto"):
            line += " \u2699"
        out.append(line)
    out.append("\n\u2699 — зазор пересчитывается по ATR каждый день")
    out.append("Снять: /untrail SYM")
    return "\n".join(out)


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
          "APE": "apecoin", "USDT": "tether",
          "1INCH": "1inch", "PLUME": "plume",
          "ENA": "ethena", "HPOS": "harrypotterobamasonic10in",
          "SOL": "solana", "LDO": "lido-dao", "SUI": "sui"}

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
    best = worst = None
    rows = [r for r in rows if r[0] == "USDT" or r[3] >= 1]     # пыль и нули прячем
    try:
        _bk = cost_book(cfg, state, {k: v for k, v in (state.get("cost_base") or {}).items()
                                     if not k.startswith("_")})
    except Exception:
        _bk = {}

    def _line(sym, q, p, v):
        cid = CG_IDS.get(sym)
        c24 = (mkt.get(cid, {}) if cid else {}).get("c24")
        tgt = tg_w.get(sym)
        mark = ""
        if is_hold(cfg, sym):
            mark = " | держим"
        elif tgt is not None:
            mark = " | цель $" + str(tgt) + " (" + str(round(v / tgt * 100)) + "%)"
        _b = _bk.get(sym) or {}
        if _b.get("avg"):
            mark += " | вход $" + fmt(_sig(_b["avg"])) + ("*" if _b.get("est") else "") + \
                " (" + _pct((p / _b["avg"] - 1) * 100) + ")"
        return sym + " " + fmt(q) + " × $" + fmt(p) + " = $" + str(round(v)) + " " + _pct(c24) + mark, c24

    groups = [("USDT", [r for r in rows if r[0] == "USDT"])]
    if cfg.get("sleeves"):
        for key in ("mm", "own"):
            groups.append((key, [r for r in rows if r[0] != "USDT" and sleeve_of(cfg, r[0]) == key]))
        groups.append(("other", [r for r in rows if r[0] != "USDT" and sleeve_of(cfg, r[0]) not in ("mm", "own")]))
    else:
        groups.append(("all", [r for r in rows if r[0] != "USDT"]))
    for key, grp in groups:
        if not grp:
            continue
        out.append("")
        if key in SLEEVE_NAME:
            sv = sum(r[3] for r in grp)
            out.append("<b>" + SLEEVE_NAME[key] + " — $" + str(round(sv)) + "</b> (" +
                       str(round(sv / total * 100)) + "% портфеля)")
        elif key == "other":
            out.append("<b>Вне частей</b>")
        for sym, q, p, v in grp:
            ln, c24 = _line(sym, q, p, v)
            out.append(ln)
            if c24 is not None and sym != "USDT":
                if best is None or c24 > best[1]:
                    best = (sym, c24)
                if worst is None or c24 < worst[1]:
                    worst = (sym, c24)
        if key == "USDT" and cfg.get("sleeves"):
            need, res, usdt = sleeve_cash(cfg, prices)
            out.append("  на часть ММ ~$" + str(round(need["mm"])) + " | на Algrtm ~$" +
                       str(round(need["own"])) + " | резерв ~$" + str(round(res)))
    if best and worst:
        out.append("")
        out.append("Лучшая за сутки: " + best[0] + " " + _pct(best[1]) +
                   " | худшая: " + worst[0] + " " + _pct(worst[1]))
    need = [s for s in tg_w if s not in {r[0] for r in rows} and s != "USDT"]
    if need:
        out.append("Ещё не куплены: " + ", ".join(sorted(need)))
    return "\n".join(out)


def _tcell(x, w, star=False):
    t = "—" if x is None else (("+" if x >= 0 else "") + str(round(float(x), 1)))
    return (t + ("*" if star else " ")).rjust(w)


def _p6(x):
    """Цена не длиннее 6 символов: 2736 / 147.6 / 13.59 / 7.833 / 0.4349 / 4.5e-6."""
    if x is None or x <= 0:
        return "—"
    if x >= 1000:
        return str(int(round(x)))
    if x >= 100:
        return "%.1f" % x
    if x >= 10:
        return "%.2f" % x
    if x >= 1:
        return "%.3f" % x
    if x >= 0.001:
        return ("%.4f" % x)[:6]
    m, e = ("%.1e" % x).split("e")
    return m + "e" + str(int(e))


def pf_summary(cfg, state, prices):
    """Сводка таблицей под списком портфеля: Актив | $ | Покупка | Текущая | P&L%.
    Моноширинный блок <pre>, ширина ≤ 32 символа (телефон без переносов). v10.9: по частям."""
    import html as _h
    total, rows = pf_value(cfg, prices)
    rows = [r for r in rows if r[0] != "USDT" and r[3] >= 1]
    rows.sort(key=lambda r: -r[3])
    try:
        _bk = cost_book(cfg, state, {k: v for k, v in (state.get("cost_base") or {}).items()
                                     if not k.startswith("_")})
    except Exception:
        _bk = {}
    tb = ["Актив" + "$".rjust(5) + "Покуп.".rjust(7) + "Текущ.".rjust(7) + "P&L% ".rjust(7)]
    if cfg.get("sleeves"):
        groups = [("ММ", [r for r in rows if sleeve_of(cfg, r[0]) == "mm"]),
                  ("Algrtm", [r for r in rows if sleeve_of(cfg, r[0]) == "own"]),
                  ("Прочее", [r for r in rows if sleeve_of(cfg, r[0]) not in ("mm", "own")])]
    else:
        groups = [("", rows)]
    inv = cur = 0.0
    subs = []

    def _tot(label, c_, i_):
        return (label[:4].ljust(4) + str(int(round(c_))).rjust(6) + ("$" + str(int(round(i_)))).rjust(7) +
                "".rjust(7) + _tcell((c_ / i_ - 1) * 100, 7))

    for gname, grp in groups:
        if not grp:
            continue
        tb.append(("-- " + gname + " ").ljust(31, "-") if gname else "-" * 31)
        gi = gc = 0.0
        for sym, q, p, v in grp:
            b = _bk.get(sym) or {}
            avg = b.get("avg")
            pl = (p / avg - 1) * 100 if avg else None
            if avg:
                gi += avg * q
                gc += v
            tb.append(sym[:5].ljust(5) + str(int(round(v))).rjust(5) + _p6(avg).rjust(7) +
                      _p6(p).rjust(7) + _tcell(pl, 7, bool(b.get("est")) and pl is not None))
        if gi and gname and len(groups) > 1:
            tb.append(_tot("Итог", gc, gi))
            subs.append((gname, gi, gc))
        inv += gi
        cur += gc
    if inv:
        tb.append("=" * 31)
        tb.append(_tot("Всё", cur, inv))
    out = ["\U0001F4CB <b>Сводка</b>", "<pre>" + _h.escape("\n".join(tb)) + "</pre>"]
    for gname, gi, gc in subs:
        out.append(gname + ": вложено $" + str(round(gi)) + " → $" + str(round(gc)) +
                   " (" + ("+" if gc >= gi else "") + str(round(gc - gi)) + "$)")
    if inv:
        out.append("Вложено в монеты $" + str(round(inv)) + " → сейчас $" + str(round(cur)) +
                   " (" + ("+" if cur >= inv else "") + str(round(cur - inv)) + "$)")
    out.append("Покупка — средняя цена входа, * — оценочная (поправить: /cost МОНЕТА ЦЕНА)")
    return "\n".join(out)


def cmd_portfolio_tbl(cfg, state, prices):
    """/portfolio v10.8: прежний подробный список + сводка таблицей ниже."""
    body = cmd_portfolio73(cfg, state, prices)
    try:
        return body + "\n\n" + pf_summary(cfg, state, prices)
    except Exception as e:
        return body + "\n\n(сводка не собралась: " + str(e)[:100] + ")"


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


TREND_ICON = {"trend_up": "\u25B2", "trend_down": "\u25BC", "range": "\u2194\uFE0F",
              "squeeze": "\u25C6", "parabola": "\U0001F680", "distribution": "\u26A0\uFE0F"}


def trend_tag(state, sym):
    """«▼ тренд вниз» по дневной фазе монеты."""
    r = (state.get("market", {}).get("regimes", {}) or {}).get(sym) or {}
    g = r.get("regime")
    if not g:
        return "тренд ?"
    return TREND_ICON.get(g, "") + " " + REGIME_RU.get(g, g)


def _ddmm(day):
    try:
        return day[8:10] + "." + day[5:7]
    except Exception:
        return "?"


def ref_line(lad, p):
    """«уровни от 11.10 при $0.19, сейчас −4%»."""
    ref = lad.get("ref_price")
    if not ref:
        return ""
    return ("уровни от " + _ddmm(lad.get("ref_day", "")) + " при $" + fmt(ref) +
            ((", сейчас " + _pct((p / float(ref) - 1) * 100)) if p else ""))


def _step_txt(i, s, p):
    usd = round(float(s.get("usd", 0) or 0))
    name = "рынок" if not s.get("price") else ("Т" + str(i) + " " + fmt(s["price"]))
    if s.get("done"):
        return "\u2705 " + name
    if usd <= 0:
        return ""
    if not s.get("price"):
        return name + " $" + str(usd) + " \U0001F535пора"
    if p and p <= float(s["price"]):
        return name + " $" + str(usd) + " \U0001F535пора"
    return name + " $" + str(usd) + ((" (" + _pct((float(s["price"]) / p - 1) * 100) + ")")
                                     if p else "")


def cmd_levels(cfg, state, prices=None):
    prices = prices or _last_prices or {}
    out = ["\U0001F4C8 <b>УРОВНИ</b>"]
    last = state.get("levels_recalc")
    out.append("Пересчёт: ночь вс→пн + при движении монеты на " +
               str(cfg.get("drift_pct", 20)) + "%. Последний общий: " + (last or "ещё не было"))
    out.append("Формат: ✅ куплено · 🔵 пора покупать · (−6%) сколько ещё до уровня\n")
    for sym in sorted(cfg.get("ladders", {})):
        lad = cfg["ladders"][sym]
        p = _price_of(cfg, prices, sym)
        head = "<b>" + sym + "</b> $" + (fmt(p) if p else "?") + " · " + trend_tag(state, sym)
        rl = ref_line(lad, p)
        steps = [t for t in (_step_txt(i, st, p) for i, st in enumerate(lad.get("steps", []))) if t]
        inv = float(lad.get("invalidate", 0) or 0)
        tail = ("слом " + fmt(inv) + ((" (" + _pct((inv / p - 1) * 100) + ")") if p and inv else ""))
        if lad.get("paused"):
            tail += " · \u23F8 пауза"
        out.append(head + ("\n   " + rl if rl else ""))
        out.append("   " + (" · ".join(steps) if steps else "все шаги куплены") + " | " + tail)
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
    tr = state.get("trail", {}).get(sym)
    if tr:
        stop = float(tr["max"]) * (1 - float(tr["pct"]) / 100)
        out.append("\U0001F6E1 Трейлинг: -" + str(tr["pct"]) + "% от пика $" +
                   fmt(tr["max"]) + " \u2192 стоп $" + fmt(stop) +
                   (("  (запас " + str(round((p / stop - 1) * 100, 1)) + "%)")
                    if p else "") + ("  \u2699 по ATR" if tr.get("auto") else ""))
    elif q:
        out.append("\U0001F6E1 Трейлинг: не стоит")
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


# ---------- v9.7: цикл BTC (AHR999 + MVRV Z) ----------
_CYCLE = {}
CM_URL = ("https://community-api.coinmetrics.io/v4/timeseries/asset-metrics?assets=btc"
          "&metrics=CapMVRVCur,CapMrktCurUSD&frequency=1d&page_size=10000")
AHR_HOT, AHR_SELL, AHR_LOW = 1.2, 3.0, 0.45


def _ahr_zone(a):
    if a is None:
        return "нет данных"
    if a < AHR_LOW:
        return "дно — набирать на полную"
    if a < AHR_HOT:
        return "обычный набор по лестнице"
    if a < AHR_SELL:
        return "дорого — новые входы только на откатах"
    return "перегрев — фиксировать прибыль"


def _z_zone(z):
    if z is None:
        return ""
    if z < 0:
        return "дно цикла"
    if z < 2:
        return "накопление / ранний бык"
    if z < 5:
        return "бычья фаза — держать, частично фиксировать"
    return "перегрев цикла"


def ahr999(closes, day, price=None):
    """AHR999 = (P / 200-дн. средняя стоимость DCA) × (P / модельная цена по возрасту сети)."""
    w = [c for c in closes[-200:] if c > 0]
    if len(w) < 150:
        return None, None, None
    gm = math.exp(sum(math.log(c) for c in w) / len(w))
    age = (day - datetime(2009, 1, 3, tzinfo=timezone.utc).date()).days
    est = 10 ** (5.84 * math.log10(age) - 17.01)
    p = price or w[-1]
    return round(p / gm * p / est, 3), gm, est


def mvrv_z():
    """MVRV Z-Score из бесплатного API CoinMetrics: (капа − реализованная) / σ(капы)."""
    url, rows = CM_URL + "&paging_from=start", []
    for _ in range(4):
        d = _get(url, timeout=40)
        rows += d.get("data", [])
        url = d.get("next_page_url")
        if not url:
            break
    caps, last = [], None
    for r in rows:
        try:
            mc, mv = float(r["CapMrktCurUSD"]), float(r["CapMVRVCur"])
        except Exception:
            continue
        caps.append(mc)
        last = (mc, mv, r["time"][:10])
    if len(caps) < 1000 or not last:
        return None
    mean = sum(caps) / len(caps)
    sd = math.sqrt(sum((c - mean) ** 2 for c in caps) / len(caps))
    mc, mv, day = last
    return {"z": round((mc - mc / mv) / sd, 2), "mvrv": round(mv, 2), "day": day}


def cycle_compute(state):
    """Раз в сутки: AHR999 и MVRV Z в state['market']['cycle']."""
    mk = state.setdefault("market", {})
    cy = dict(mk.get("cycle") or {})
    old_zone = cy.get("zone")
    try:
        cs = fetch_daily("BTC", 220)
        today = datetime.now(timezone.utc).date()
        a, gm, est = ahr999([c["c"] for c in cs], today)
        if a is not None:
            cy.update({"ahr": a, "gm": gm, "est": est, "ahr_day": str(today)})
    except Exception as e:
        print("[cycle] ahr", e, flush=True)
    try:
        z = mvrv_z()
        if z:
            cy.update(z)
    except Exception as e:
        print("[cycle] mvrv", e, flush=True)
    if cy.get("ahr") is not None:
        cy["zone"] = _ahr_zone(cy["ahr"])
        if old_zone and old_zone != cy["zone"]:
            cy["zone_alert"] = ("\U0001F9ED <b>Цикл BTC: смена зоны</b>\nAHR999 " + str(cy["ahr"]) +
                                ": " + old_zone + " → <b>" + cy["zone"] + "</b>" +
                                ("\n⏸ Новые входы «по рынку» бот больше не предлагает, только уровни"
                                 if cy["ahr"] >= AHR_HOT else ""))
    mk["cycle"] = cy
    _cycle_sync(state)
    return cy


def _cycle_sync(state):
    _CYCLE.clear()
    _CYCLE.update(state.get("market", {}).get("cycle") or {})


def cycle_live(prices=None, cfg=None):
    """AHR999 по живой цене BTC (база — дневной расчёт)."""
    a = _CYCLE.get("ahr")
    if prices and cfg and _CYCLE.get("gm") and _CYCLE.get("est"):
        p = _price_of(cfg, prices, "BTC")
        if p:
            a = round(p / _CYCLE["gm"] * p / _CYCLE["est"], 3)
    return a


def cycle_hot(cfg):
    a = _CYCLE.get("ahr")
    return bool(cfg.get("cycle_rule", True) and a is not None and a >= AHR_HOT)


def cycle_line(cfg=None, prices=None):
    a = _CYCLE.get("ahr")              # дневное значение — то же, по которому работает правило
    if a is None:
        return ""
    z = _CYCLE.get("z")
    return ("Цикл BTC: AHR999 <b>" + str(a) + "</b> — " + _ahr_zone(a) +
            ((" | MVRV Z " + str(z) + " — " + _z_zone(z)) if z is not None else ""))


def cmd_cycle(cfg, state, prices, arg=""):
    if arg in ("on", "off"):
        cfg["cycle_rule"] = arg == "on"
        save_json(CONFIG_FILE, cfg)
        return "Правило цикла " + ("ВКЛ" if arg == "on" else "ВЫКЛ") + \
               ": при AHR999 ≥ " + str(AHR_HOT) + " бот не предлагает входы по рынку"
    if arg == "now" or not _CYCLE:
        cycle_compute(state)
        save_json(STATE_FILE, state)
    a = cycle_live(prices, cfg)
    if a is None:
        return "Цикл BTC: данных пока нет (нужны 200 дневных свечей BTC). /cycle now"
    z, mv = _CYCLE.get("z"), _CYCLE.get("mvrv")
    return ("\U0001F9ED <b>ЦИКЛ BTC</b>\n"
            "AHR999: <b>" + str(_CYCLE.get("ahr")) + "</b> на закрытии дня, сейчас " + str(a) +
            " — " + _ahr_zone(_CYCLE.get("ahr")) + "\n"
            "  200-дн. стоимость DCA $" + fmt(round(_CYCLE.get("gm", 0))) +
            ", модельная цена $" + fmt(round(_CYCLE.get("est", 0))) + "\n"
            "  зоны: <0.45 дно | 0.45–1.2 набор | 1.2–3 только откаты | >3 фиксация\n" +
            (("MVRV Z: <b>" + str(z) + "</b> — " + _z_zone(z) + " (MVRV " + str(mv) +
              ", на " + str(_CYCLE.get("day")) + ")\n"
              "  зоны: <0 дно | 0–2 накопление | 2–5 бык | >5 перегрев\n") if z is not None
             else "MVRV Z: источник недоступен\n") +
            "\nПравило: " + ("ВКЛ" if cfg.get("cycle_rule", True) else "ВЫКЛ") +
            " — при AHR999 ≥ 1.2 бот перестаёт предлагать «начать по рынку», "
            "лестницы работают только от уровней; ≥ 3 — напоминает фиксировать.\n"
            "Это контекст, не сигнал разворота. /cycle on|off|now")


def ladder_due(lad, p):
    """Все неисполненные транши, которые уже «пора» брать по цене p:
    транш по рынку (цена 0) — всегда, Т1/Т2 — если цена дошла.
    Возвращает (индексы, сумма $, индексы ценовых уровней из них)."""
    steps = lad.get("steps", [])
    due = [i for i, s in enumerate(steps)
           if not s.get("done") and float(s.get("usd", 0) or 0) > 0
           and (not s.get("price") or p <= float(s["price"]))]
    priced = [i for i in due if steps[i].get("price")]
    return due, sum(float(steps[i]["usd"]) for i in due), priced


def _due_parts(lad, due):
    st = lad["steps"]
    return " + ".join(("пропущенный по рынку" if not st[i].get("price") else "Т" + str(i)) +
                      " $" + str(round(float(st[i]["usd"]))) for i in due)


def ladder_buy_now(cfg, sym, lad, p):
    """Сколько купить СЕЙЧАС, сверяясь с реальным остатком, а не с галочками траншей.
    Никогда не больше, чем не хватает до цели, и с резервом на уровни ниже цены."""
    if is_hold(cfg, sym):      # v10.9: «держим» — не докупаем
        return 0.0, [], [], None, float(cfg.get("holdings", {}).get(sym, 0) or 0) * p, 0.0
    due, due_sum, hit = ladder_due(lad, p)
    steps = lad.get("steps", [])
    hot = cycle_hot(cfg)
    if hot:                    # цикл перегрет: транши «по рынку» не берём, только уровни
        due = [i for i in due if steps[i].get("price")]
        due_sum = sum(float(steps[i]["usd"]) for i in due)
    reserved = sum(float(s.get("usd", 0) or 0) for i, s in enumerate(steps)
                   if not s.get("done") and i not in due and not (hot and not s.get("price")))
    tgt = float(cfg.get("targets_usd", TARGETS_USD).get(sym) or lad.get("target_usd") or 0)
    have = float(cfg.get("holdings", {}).get(sym, 0) or 0) * p
    if tgt <= 0:
        return due_sum, due, hit, None, have, reserved
    gap = tgt - have
    now = max(0.0, min(due_sum, gap - reserved))
    return now, due, hit, gap, have, reserved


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
        usd, due, hit, gap, have, reserved = ladder_buy_now(cfg, sym, lad, p)
        if not hit or usd < 20:
            continue
        key = sym + ":" + str(max(hit))
        if time.time() - float(fired.get(key, 0)) < 6 * 3600:
            continue
        fired[key] = time.time()
        usd = round(usd)
        top = max(hit)
        _, plain, _ = ladder_due(lad, p)
        missed = [i for i in due if i < top] if round(usd) >= round(plain) else []
        alerts.append("\U0001F535 <b>" + sym + "</b> $" + fmt(p) + " — дошла до Т" + str(top) +
                      " $" + fmt(lad["steps"][top]["price"]) +
                      "\nКупить сейчас: <b>$" + str(usd) + "</b> ≈ " +
                      fmt(round(usd / p, 6)) + " " + sym +
                      "\n" + trend_tag(state, sym) +
                      ((" · " + ref_line(lad, p)) if ref_line(lad, p) else "") +
                      ("\n(" + _due_parts(lad, due) + " — сумма включает транши, "
                       "которые ты не взял раньше)" if missed else "") +
                      (("\n(уже есть $" + str(round(have)) + " из $" + str(round(have + gap)) +
                        "; ниже ещё ждут уровни на $" + str(round(reserved)) + ")")
                       if gap is not None and round(usd) < round(plain) else "") +
                      "\nКупишь — пришли скрин, бот закроет транши сам")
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
                "MNT", "TWT", "PEPE", "APT", "LTC", "STRK", "1INCH", "PLUME", "APE",
                "ENA", "HPOS"]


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
NO_CDC = {"MNT", "TWT", "PLUME", "HPOS"}

# как монету называет кошелёк -> как её зовёт бот
ALIASES = {"BITCOIN": "HPOS", "HPOS10I": "HPOS", "HARRYPOTTER": "HPOS",
           "HARRYPOTTEROBAMASONIC10INU": "HPOS"}  # на Crypto.com не торгуются — свечи из CoinGecko

TARGETS_USD = {"ETH": 2000, "LINK": 1500, "AAVE": 1500, "HYPE": 1000,
               "ONDO": 1000, "UNI": 1000, "ARB": 1000, "TAO": 1000,
               "MNT": 1000, "TWT": 1000, "PEPE": 1000, "APT": 1000,
               "LTC": 1000, "STRK": 500,
               "1INCH": 1000, "PLUME": 500, "APE": 1000,
               "ENA": 1000, "HPOS": 1000}
SWING_COINS = ["ETH", "LINK", "HYPE", "ONDO", "UNI", "ARB", "TAO", "AAVE",
               "MNT", "TWT", "PEPE", "APT", "LTC", "STRK", "1INCH", "APE", "ENA"]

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
    return sorted(s for s in syms if s not in ("USDT", "USDC", "GRAM",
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
    try:
        cycle_compute(state)
    except Exception as e:
        print("[cycle]", e, flush=True)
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
    if cycle_line(cfg, prices):
        out.append(cycle_line(cfg, prices) + " (/cycle)")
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
        if _tgt_fill(cfg, prices, sym) >= 100:
            continue                      # цель выполнена — докупать нечего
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


def _tgt_fill(cfg, prices, sym):
    """% выполнения цели по монете (0 если цели нет/цены нет)."""
    tgt = float(cfg.get("targets_usd", TARGETS_USD).get(sym) or 0)
    p = _price_of(cfg, prices, sym) if prices else None
    if tgt <= 0 or not p:
        return 0.0
    return float(cfg.get("holdings", {}).get(sym, 0) or 0) * p / tgt * 100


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
        fill = _tgt_fill(cfg, prices, sym)
        full = fill >= 100
        mark = "\U0001F536" if ks >= 3 else ("\U0001F537" if kb >= 3 and not full else "▫️")
        rows.append(mark + " " + sym + " $" + fmt(info["price"]) + " | продажа " +
                    str(ks) + "/7 | откуп " + (("— цель " + str(round(fill)) + "%") if full
                                               else str(kb) + "/4") +
                    " | 7д " + _pct(info["ret7"]))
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
        if held <= 0 or not inv or is_hold(cfg, sym):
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
    lines = []
    if _CYCLE.get("ahr") is not None:
        lines.append("ЦИКЛ BTC: AHR999 " + str(_CYCLE["ahr"]) + " (" + _ahr_zone(_CYCLE["ahr"]) + ")" +
                     ((", MVRV Z " + str(_CYCLE["z"]) + " (" + _z_zone(_CYCLE["z"]) + ")")
                      if _CYCLE.get("z") is not None else ""))
    lines += ["РЫНОК (слой 0): BTC " + REGIME_RU.get(m["btc"], m["btc"]) +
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
    tr = {s_: v for s_, v in state.get("trail", {}).items()
          if not v.get("auto") or ladder_complete(cfg, s_)}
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


def _vt(v):
    try:
        return tuple(int(x) for x in str(v).split("."))
    except Exception:
        return (0,)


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
    rv = _ver_of(text)
    if _vt(rv) <= _vt(VERSION):
        return ("На GitHub v" + rv + " — не новее текущей v" + VERSION +
                ", не ставлю (защита от отката)") if force else None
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


# ---------- v9.0: упрощение — /today, тихий режим, трейлинг по набранной лестнице ----------

def ladder_complete(cfg, sym):
    """Лестница набрана: нет лестницы или все транши исполнены."""
    lad = cfg.get("ladders", {}).get(sym)
    if not lad:
        return True
    return all(s.get("done") for s in lad.get("steps", []))


def auto_trail_arm(cfg, state, prices):
    """Лестница набралась, позиция есть, трейлинга нет — ставим по ATR."""
    out = []
    tr = state.setdefault("trail", {})
    h = cfg.get("holdings", {})
    for sym in cfg.get("ladders", {}):
        if sym in tr or not ladder_complete(cfg, sym):
            continue
        p = _price_of(cfg, prices, sym)
        if not p or float(h.get(sym, 0) or 0) * p < 50:
            continue
        if state.get("armed_" + sym):
            continue
        msg = cmd_trail(state, cfg, sym, None, p)
        state["armed_" + sym] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if msg.startswith("Трейлинг"):
            out.append("\U0001F6E1 Лестница " + sym + " набрана. " + msg)
    return out


def _quiet(cfg):
    return cfg.get("quiet", True)


def cmd_today(cfg, state, prices):
    """Одна команда: что делать сегодня. Всё считается в момент запроса."""
    h = cfg.get("holdings", {})
    tg = cfg.get("targets_usd", TARGETS_USD)
    lad_all = cfg.get("ladders", {})
    usdt = float(h.get("USDT", 0) or 0)
    act, start, guard = [], [], []
    need = 0
    for sym in sorted(lad_all):
        lad = lad_all[sym]
        p = _price_of(cfg, prices, sym)
        if not p:
            continue
        inv = float(lad.get("invalidate") or 0)
        val = float(h.get(sym, 0) or 0) * p
        if inv and p < inv:
            if val >= 20:
                guard.append("\U0001F534 " + sym + " $" + fmt(p) + " ниже слома $" +
                             fmt(inv) + " — выход по закрытию недели")
            continue
        if lad.get("paused"):
            continue
        usd, due, hit, gap, have, reserved = ladder_buy_now(cfg, sym, lad, p)
        if usd < 20:
            continue
        _, plain, _ = ladder_due(lad, p)
        if hit:
            top = max(hit)
            note = ""
            if round(usd) < round(plain) and gap is not None:
                note = " (есть $" + str(round(have)) + " из $" + str(round(have + gap)) + \
                       (", ещё $" + str(round(reserved)) + " ждут ниже" if reserved else "") + ")"
            elif len(due) > 1:
                note = " (" + _due_parts(lad, due) + ")"
            act.append("\U0001F535 Купить " + sym + " <b>$" + str(round(usd)) + "</b> — цена $" +
                       fmt(p) + " ниже Т" + str(top) + " $" + fmt(lad["steps"][top]["price"]) + note +
                       "\n     " + trend_tag(state, sym) +
                       ((" · " + ref_line(lad, p)) if ref_line(lad, p) else ""))
            need += usd
        else:
            start.append(sym + " $" + str(round(usd)) + " " + TREND_ICON.get(
                ((state.get("market", {}).get("regimes", {}) or {}).get(sym) or {}).get("regime"), ""))
            need += usd
    for sym, q in h.items():
        if sym in STABLES:
            continue
        p = _price_of(cfg, prices, sym)
        if not p:
            continue
        val = float(q or 0) * p
        t = tg.get(sym)
        if t and val > t * 1.3:
            cut = (val - t) / p
            act.append("\u2702\uFE0F Подрезать " + sym + ": продать " + fmt(round(cut)) +
                       " шт ≈ $" + str(round(val - t)) + " (сейчас " +
                       str(round(val / t * 100)) + "% цели)")
        elif not t and val >= 50:
            act.append("\U0001F4E4 Продать " + sym + " ≈ $" + str(round(val)) +
                       " — нет в плане")
    for sym, v in state.get("trail", {}).items():
        if v.get("auto") and not ladder_complete(cfg, sym):
            continue
        p = _price_of(cfg, prices, sym)
        if not p:
            continue
        stop = float(v["max"]) * (1 - float(v["pct"]) / 100)
        room = (p / stop - 1) * 100
        if room < 5:
            guard.append("\u26A0\uFE0F " + sym + ": до трейлинга " + str(round(room, 1)) +
                         "% (стоп $" + fmt(stop) + ")")
    out = ["\U0001F4C5 <b>СЕГОДНЯ</b> " + datetime.now(timezone.utc).strftime("%d.%m")]
    if start:
        out.append("\n<b>Начать по рынку</b> (первый транш; ▲ рост ▼ падение ↔️ боковик):")
        out.append("  " + ", ".join(start))
    if act:
        out.append("\n<b>Действия:</b>")
        out += act
    if not start and not act:
        out.append("\nНичего делать не нужно. Ждём уровни")
    if need:
        out.append("\nНужно USDT: $" + str(round(need)) + " | есть $" + str(round(usdt)) +
                   ("" if usdt >= need else "  \u26A0\uFE0F не хватает"))
    out.append("\n<b>Защита:</b> " + ("всё цело" if not guard else ""))
    out += guard
    try:
        m = market_mode(cfg, state)
        btc = _price_of(cfg, prices, "BTC")
        out.append("\n<b>Рынок:</b> BTC " + ("$" + fmt(btc) + " " if btc else "") +
                   REGIME_RU.get(m["btc"], m["btc"]) +
                   ((", " + str(m["breadth"]) + " из " + str(m["breadth_total"]) +
                     " альтов выше средней") if m.get("breadth_total") else ""))
    except Exception:
        pass
    try:
        total, plan, res, pct = plan_reserve(cfg, prices)
        if pct < 15:
            out.append("\u26A0\uFE0F Резерв USDT по плану " + str(round(pct)) +
                       "% — ниже правила 15% (/target)")
    except Exception:
        pass
    cl = cycle_line(cfg, prices)
    if cl:
        out.append(cl)
        a = _CYCLE.get("ahr")
        if cycle_hot(cfg):
            out.append("\u23F8 Входы «по рынку» на паузе — цикл дорогой, покупаем только на уровнях")
        if a is not None and a >= AHR_SELL:
            out.append("\U0001F4B0 AHR999 ≥ 3 — фаза фиксации: продавай часть позиций по плану выхода")
    sw = cfg.get("swing", {})
    out.append("Свинг: " + sw.get("mode", "paper") +
               (" | тихий режим: только сделки и защита" if _quiet(cfg) else ""))
    return "\n".join(out)


# ---------- v9.1: смена цели по монете ----------

SINGLE_SHOT = ()      # v10.9: STRK/PLUME тоже лесенкой (было — одна покупка)


def set_target(cfg, state, prices, sym, usd):
    """Новая цель в $: пересобирает лестницу под остаток до цели."""
    sym = sym.upper()
    usd = float(usd)
    cfg.setdefault("targets_usd", dict(TARGETS_USD))[sym] = int(usd)
    p = _price_of(cfg, prices, sym)
    if not p:
        save_json(CONFIG_FILE, cfg)
        return sym + ": цель $" + str(int(usd)) + " (цены нет — лестницу пересоберу позже: /target " + sym + " " + str(int(usd)) + ")"
    have = float(cfg.get("holdings", {}).get(sym, 0) or 0) * p
    rest = max(0, round(usd - have))
    det = state.get("market", {}).get("regimes", {}).get(sym, {}).get("det")
    t1, t2, inv = _ladder_levels(sym, p, det) if det else (
        _sig(p * 0.9), _sig(p * 0.8), _sig(p * 0.7))
    old = cfg.setdefault("ladders", {}).get(sym, {})
    done = rest < 50
    if sym in SINGLE_SHOT:
        steps = [{"price": 0, "share": 100, "usd": rest, "done": done}]
        how = "одна покупка по рынку $" + str(rest)
    elif have >= usd * 0.3:          # позиция уже начата — докупаем на откатах
        a = round(rest / 2)
        steps = [{"price": 0, "share": 0, "usd": 0, "done": True},
                 {"price": t1, "share": 50, "usd": a, "done": done},
                 {"price": t2, "share": 50, "usd": rest - a, "done": done}]
        how = "докупить на откатах: Т1 $" + fmt(t1) + " — $" + str(a) + \
              ", Т2 $" + fmt(t2) + " — $" + str(rest - a)
    else:
        a, b = round(rest * 0.5), round(rest * 0.25)
        steps = [{"price": 0, "share": 50, "usd": a, "done": done},
                 {"price": t1, "share": 25, "usd": b, "done": done},
                 {"price": t2, "share": 25, "usd": rest - a - b, "done": done}]
        how = "по рынку $" + str(a) + ", Т1 $" + fmt(t1) + " — $" + str(b) + \
              ", Т2 $" + fmt(t2) + " — $" + str(rest - a - b)
    old_inv = old.get("invalidate")
    lo_step = min([float(x["price"]) for x in steps if x.get("price")] or [p])
    if old_inv and float(old_inv) < lo_step * 0.97:
        inv = old_inv                    # старый слом годится, только если он ниже новых уровней
    elif inv >= lo_step * 0.97:
        inv = _sig(lo_step * 0.94)
    cfg["ladders"][sym] = {"budget": rest, "invalidate": inv,
                           "target_usd": int(usd), "steps": steps,
                           "paused": old.get("paused", False)}
    _set_ref(cfg, prices, {sym})
    save_json(CONFIG_FILE, cfg)
    if done:
        return sym + ": цель $" + str(int(usd)) + " — уже набрано ($" + str(round(have)) + ")"
    return (sym + ": цель $" + str(int(usd)) + ", есть $" + str(round(have)) +
            ", осталось $" + str(rest) + "\n   " + how)


def plan_reserve(cfg, prices):
    """Сколько USDT останется, если план исполнить целиком."""
    total, _ = pf_value(cfg, prices)
    tg = cfg.get("targets_usd", TARGETS_USD)
    plan = sum(float(v) for v in tg.values())
    res = total - plan
    return total, plan, res, (res / total * 100 if total else 0)


def cmd_target(cfg, state, prices, a):
    if len(a) == 2:
        try:
            return set_target(cfg, state, prices, a[0], float(a[1]))
        except ValueError:
            return "Формат: /target SYM СУММА, например /target 1INCH 1000"
    tg = cfg.get("targets_usd", TARGETS_USD)
    out = ["\U0001F3AF <b>Цели портфеля</b>"]
    for sym, v in sorted(tg.items(), key=lambda x: -x[1]):
        out.append(sym + " $" + str(v))
    total, plan, res, pct = plan_reserve(cfg, prices)
    out.append("\nИтого в монетах: $" + str(round(plan)) + " из $" + str(round(total)))
    out.append("Резерв USDT по плану: $" + str(round(res)) + " (" + str(round(pct, 1)) +
               "%)" + ("" if pct >= 15 else "  \u26A0\uFE0F правило — не ниже 15%"))
    out.append("\nИзменить: /target SYM СУММА")
    return "\n".join(out)


def migrate_91(cfg, state, prices):
    if state.get("migrated_91") or not state.get("migrated_90"):
        return None
    lines = []
    for sym, usd in (("1INCH", 1000), ("APE", 1000), ("STRK", 500), ("PLUME", 500)):
        lines.append(set_target(cfg, state, prices, sym, usd))
    state["migrated_91"] = True
    save_json(STATE_FILE, state)
    total, plan, res, pct = plan_reserve(cfg, prices)
    return ("\U0001F3AF <b>v9.1: новые цели</b>\n" + "\n".join("• " + l for l in lines) +
            "\n\nПлан в монетах: $" + str(round(plan)) + " из $" + str(round(total)) +
            "\nРезерв USDT: $" + str(round(res)) + " (" + str(round(pct, 1)) + "%)" +
            ("" if pct >= 15 else "  \u26A0\uFE0F ниже правила 15%") +
            "\nВсе цели: /target")


def migrate_94(cfg, state, prices):
    if state.get("migrated_94") or not state.get("migrated_91"):
        return None
    for sym in ("ENA", "HPOS"):
        if not find_coin(cfg, sym):
            cfg["coins"].append({"symbol": sym, "coingecko_id": CG_IDS[sym], "levels": []})
    need = [CG_IDS[s] for s in ("ENA", "HPOS", "ETH") if CG_IDS[s] not in prices]
    if need:
        try:
            prices = dict(prices, **fetch_prices(need))
        except Exception as e:
            print("[mig94]", e, flush=True)
    tries = state.get("mig94_tries", 0) + 1
    state["mig94_tries"] = tries
    if (not _price_of(cfg, prices, "ENA") or not _price_of(cfg, prices, "HPOS")) and tries < 5:
        save_json(CONFIG_FILE, cfg)
        save_json(STATE_FILE, state)
        return None
    lines = [set_target(cfg, state, prices, s, v)
             for s, v in (("ETH", 2000), ("ENA", 1000), ("HPOS", 1000))]
    state["migrated_94"] = True
    save_json(STATE_FILE, state)
    total, plan, res, pct = plan_reserve(cfg, prices)
    return ("\U0001F3AF <b>v9.4: ENA и HarryPotter в плане, ETH сокращён</b>\n" +
            "\n".join("• " + l for l in lines) +
            "\n\nHarryPotter в боте называется HPOS (в кошельке — BITCOIN/HPOS10I, скрины понимаю)" +
            "\nПлан в монетах: $" + str(round(plan)) + " из $" + str(round(total)) +
            "\nРезерв USDT: $" + str(round(res)) + " (" + str(round(pct, 1)) + "%)" +
            ("  \u26A0\uFE0F план больше портфеля" if res < 0 else
             "  \u26A0\uFE0F ниже правила 15%" if pct < 15 else "") +
            "\nВсе цели: /target")


def migrate_95(cfg, state, prices):
    if state.get("migrated_95") or not state.get("migrated_94"):
        return None
    lines = [set_target(cfg, state, prices, s, v) for s, v in (("LINK", 1500), ("AAVE", 1500))]
    state["migrated_95"] = True
    save_json(STATE_FILE, state)
    total, plan, res, pct = plan_reserve(cfg, prices)
    return ("\U0001F3AF <b>v9.5: LINK и AAVE по $1 500</b>\n" +
            "\n".join("• " + l for l in lines) +
            "\n\nПлан в монетах: $" + str(round(plan)) + " из $" + str(round(total)) +
            "\nРезерв USDT: $" + str(round(res)) + " (" + str(round(pct, 1)) + "%)" +
            "\nВсе цели: /target")


def migrate_96(cfg, state, prices):
    if state.get("migrated_96") or not state.get("migrated_95"):
        return None
    c = find_coin(cfg, "HPOS")
    if c:
        c["coingecko_id"] = CG_IDS["HPOS"]
    else:
        cfg["coins"].append({"symbol": "HPOS", "coingecko_id": CG_IDS["HPOS"], "levels": []})
    save_json(CONFIG_FILE, cfg)
    if CG_IDS["HPOS"] not in prices:
        try:
            prices = dict(prices, **fetch_prices([CG_IDS["HPOS"]]))
        except Exception as e:
            print("[mig96]", e, flush=True)
    tries = state.get("mig96_tries", 0) + 1
    state["mig96_tries"] = tries
    hp = _price_of(cfg, prices, "HPOS")
    if not hp and tries < 5:
        save_json(STATE_FILE, state)
        return None
    try:
        daily_recompute(cfg, state, force=True)   # фазы/ATR: ENA в свинге, уровни HPOS
    except Exception as e:
        print("[mig96] regimes", e, flush=True)
    tgt = float(cfg.get("targets_usd", TARGETS_USD).get("HPOS") or 1000)
    line = set_target(cfg, state, prices, "HPOS", tgt) if hp else \
        "HPOS: цены всё ещё нет — напиши мне, проверю id"
    state["migrated_96"] = True
    save_json(STATE_FILE, state)
    return ("\U0001F527 <b>v9.6: исправления</b>\n"
            "• HarryPotter: цена подтянулась ($" + (fmt(hp) if hp else "?") + ")\n  " + line +
            "\n• Кнопка «Сводка» и вопросы ИИ больше не падают на покупках в журнале"
            "\n• Свинг не предлагает откуп по монетам, где цель уже выполнена (ONDO)"
            "\n• Фазы пересчитаны — ENA появился в /swing"
            "\n• Автообновление не откатит бота на старую версию с GitHub")


def migrate_97(cfg, state, prices):
    if state.get("migrated_97") or not state.get("migrated_96"):
        return None
    try:
        cycle_compute(state)
    except Exception as e:
        print("[mig97]", e, flush=True)
    state["migrated_97"] = True
    save_json(STATE_FILE, state)
    cl = cycle_line(cfg, prices) or "Цикл BTC: данные подтянутся на суточном пересчёте"
    return ("\U0001F9ED <b>v9.7: цикл BTC</b>\n" + cl +
            "\n\n• Строка цикла теперь в «Сегодня» и /market, подробно — /cycle"
            "\n• Правило: AHR999 ≥ 1.2 — бот не предлагает входы «по рынку», только уровни;"
            " ≥ 3 — напоминает фиксировать. Смена зоны — отдельное сообщение"
            "\n• ИИ («Сводка» и вопросы) знает, как читать MVRV, AHR999, Puell, ETF-потоки,"
            " фандинг, OI и др. из постов каналов"
            "\n• Выключить правило: /cycle off")


def migrate_98(cfg, state, prices):
    if state.get("migrated_98") or not state.get("migrated_97"):
        return None
    for sym, lad in cfg.get("ladders", {}).items():     # у старых лестниц нет цены расчёта
        if not lad.get("ref_price"):
            _set_ref(cfg, prices, {sym})
    save_json(CONFIG_FILE, cfg)
    state["migrated_98"] = True
    save_json(STATE_FILE, state)
    return ("\U0001F4C8 <b>v9.8: понятные уровни</b>\n"
            "• /levels: текущая цена, тренд, цена и дата расчёта уровней, суммы шагов, "
            "что куплено и сколько % до каждого уровня и до слома\n"
            "• В алертах «дошла до Т1» и в «Сегодня» — тренд монеты и цена, от которой "
            "считались уровни\nПосмотреть: /levels")


def migrate_99(cfg, state, prices):
    if state.get("migrated_99") or not state.get("migrated_98"):
        return None
    h = cfg.get("holdings", {})
    gone = [s for s, q in list(h.items())
            if s != "USDT" and not float(q or 0)]
    if "BTC" in h and "BTC" not in cfg.get("targets_usd", TARGETS_USD):
        gone.append("BTC")
    for s in set(gone):
        h.pop(s, None)
    save_json(CONFIG_FILE, cfg)
    state["migrated_99"] = True
    save_json(STATE_FILE, state)
    return ("\U0001F9F9 <b>v9.9: чистка портфеля</b>\n"
            "• Строка «0.234 BTC» под балансом SafePal больше не читается как монета" +
            (" (убрал: " + ", ".join(sorted(set(gone))) + ")" if gone else "") +
            "\n• Нулевые остатки и пыль меньше $1 в /portfolio не показываются"
            "\n• Скрин с длинным списком монет читается целиком")


def migrate_100(cfg, state, prices):
    if state.get("migrated_100") or not state.get("migrated_99"):
        return None
    tg = cfg.get("targets_usd", TARGETS_USD)
    gr = cfg.get("groups", {})
    fixed = sorted(s_ for s_ in list(gr) if s_ in tg and gr.get(s_) != "core")
    for s_ in fixed:
        gr[s_] = "core"
    save_json(CONFIG_FILE, cfg)
    state["migrated_100"] = True
    save_json(STATE_FILE, state)
    return ("\U0001F9ED <b>v10.0: ИИ знает текущий план</b>\n"
            "• Сводка и ответы ИИ больше не советуют продавать монеты из плана набора "
            "(APE, 1INCH, HPOS и др.) по старому плану выхода\n"
            "• ИИ видит лестницы: что куплено, какие уровни «пора», сумму «купить сейчас», слом\n"
            "• Неактивные авто-трейлинги (лестница не набрана) ИИ больше не показывает как стопы" +
            (("\n• Старые метки «продать» сняты: " + ", ".join(fixed)) if fixed else ""))


def migrate_101(cfg, state, prices):
    if state.get("migrated_101") or not state.get("migrated_100"):
        return None
    state["migrated_101"] = True
    save_json(STATE_FILE, state)
    r = run_regression()
    ok = sum(1 for x in r if x[1])
    iss = health_check(cfg, state, prices)
    return ("\U0001F6E1 <b>v10.1: защита от ошибок</b>\n"
            "1) Каждый ответ ИИ проверяется по плану: совет продать монету из набора или "
            "«докупок нет» при сработавших уровнях — бот допишет поправку\n"
            "2) Раз в сутки проверка данных (цели, лестницы, метки, трейлинги) — /health\n"
            "3) " + str(len(r)) + " тестов по прошлым ошибкам: без них новая версия не "
            "установится. Сейчас: " + str(ok) + "/" + str(len(r)) + " ✅ — /tests\n\n" +
            ("Проверка данных: расхождений нет" if not iss else
             "Проверка данных нашла:\n" + "\n".join("• " + x for x in iss)))


def migrate_105(cfg, state, prices):
    if state.get("migrated_106") or not state.get("migrated_101"):
        return None
    state["migrated_106"] = True
    save_json(STATE_FILE, state)
    try:
        body = cmd_pnl(cfg, state, prices)
    except Exception as e:
        body = "Не смог посчитать: " + str(e)[:150]
    return ("\U0001F4B0 <b>v10.6: цена покупки и результат</b>\n"
            "Бот считает, по чём куплена каждая монета: сделки со скринов — по факту, покупки без скрина — "
            "по средней цене между сверками кошелька 26.09 / 07.10 / 11.10, то, что было до бота, — по цене 21.09. "
            "Каждое изменение остатка теперь пишется с ценой и датой.\n\n" + body)


def migrate_107(cfg, state, prices):
    if state.get("migrated_108") or not state.get("migrated_106"):
        return None
    state["migrated_108"] = True
    state["migrated_107"] = True
    save_json(STATE_FILE, state)
    if VERSION != "10.8":
        return None             # v10.9 пришлёт своё сообщение с портфелем
    try:
        body = pf_summary(cfg, state, prices)
    except Exception as e:
        body = "Не смог собрать: " + str(e)[:150]
    return ("\U0001F4CB <b>v10.8: сводка в портфеле</b>\n"
            "«Портфель» показывает прежний список, а под ним — таблицу: сумма, цена покупки, "
            "текущая цена, P&amp;L.\n\n" + body)


def migrate_90(cfg, state, prices):
    if state.get("migrated_90"):
        return None
    if not cfg.get("ladders"):
        return None             # ждём миграцию 7.4
    msg = []
    new = {"1INCH": 500, "PLUME": 300, "APE": 500}
    for sym, tgt in new.items():
        if not find_coin(cfg, sym):
            cfg["coins"].append({"symbol": sym, "coingecko_id": CG_IDS[sym], "levels": []})
        cfg.setdefault("targets_usd", dict(TARGETS_USD))[sym] = tgt
    need = [CG_IDS[s] for s in new if CG_IDS[s] not in prices]
    if need:
        try:
            prices = dict(prices, **fetch_prices(need))
        except Exception as e:
            print("[mig90] prices", e, flush=True)
    tries = state.get("mig90_tries", 0) + 1
    state["mig90_tries"] = tries
    h = cfg.get("holdings", {})
    regs = state.setdefault("market", {}).setdefault("regimes", {})
    for sym, tgt in new.items():
        if sym in cfg["ladders"]:
            continue
        p = _price_of(cfg, prices, sym)
        if not p:
            if tries < 5:
                save_json(CONFIG_FILE, cfg)
                return None
            continue
        det = regs.get(sym, {}).get("det")
        if not det:
            try:
                cs = fetch_daily(sym)
                if cs:
                    rg, det = classify_regime(cs)
                    regs[sym] = {"regime": rg, "det": det, "close": cs[-1]["c"],
                                 "day": datetime.now(timezone.utc).strftime("%Y-%m-%d")}
            except Exception as e:
                print("[mig90] daily", sym, e, flush=True)
        have = float(h.get(sym, 0) or 0) * p
        budget = max(0, round(tgt - have))
        done = budget < 50
        if sym == "PLUME":
            steps = [[0, 100]]
        else:
            steps = [[0, 50], [1, 25], [2, 25]]
        t1, t2, inv = _ladder_levels(sym, p, det) if det else (
            _sig(p * 0.9), _sig(p * 0.8), _sig(p * 0.7))
        pm = {0: 0, 1: t1, 2: t2}
        cfg["ladders"][sym] = {"budget": budget, "invalidate": inv, "target_usd": tgt,
                               "steps": [{"price": pm[i], "share": s,
                                          "usd": round(budget * s / 100), "done": done}
                                         for i, s in steps]}
        msg.append(sym + " цель $" + str(tgt) +
                   (" — уже набрано" if done else ", докупить $" + str(budget)))
    _set_ref(cfg, prices, set(new))
    # свинг — в бою
    cfg.setdefault("swing", {"mode": "paper", "min_conf": 55, "cooldown_days": 5})["mode"] = "live"
    cfg["quiet"] = True
    # разлок ARB: дата 23.09 была ошибочной
    ev = cfg.setdefault("events", [])
    ev[:] = [e for e in ev if not (e.get("sym") == "ARB" and e.get("date") == "2026-09-23")]
    if not any(e.get("sym") == "ARB" and e.get("date") == "2026-10-15" for e in ev):
        ev.append({"sym": "ARB", "date": "2026-10-15",
                   "what": "разлок ~92.65M ARB (~1.37% обращения, ~$20M)"})
    # авто-трейлинги на ненабранных лестницах снимаем
    off = []
    for sym, v in list(state.get("trail", {}).items()):
        if v.get("auto") and not ladder_complete(cfg, sym):
            state["trail"].pop(sym, None)
            off.append(sym)
    state["migrated_90"] = True
    save_json(CONFIG_FILE, cfg)
    save_json(STATE_FILE, state)
    return ("\u2705 <b>v9.0: упрощение</b>\n"
            "• Главная кнопка теперь «\U0001F4C5 Сегодня» (/today): что делать, защита, рынок\n"
            "• Тихий режим: пишу только про сделки, слом и свинг. Аналитика — в /market и /card\n"
            "• Свинг включён в боевой режим (live)\n"
            "• Трейлинг ставится сам, когда лестница набрана. До этого защищает слом" +
            (("\n  Снял авто-трейлинги с ненабранных: " + ", ".join(off)) if off else "") +
            "\n• Добавлены: " + ("; ".join(msg) if msg else "—") +
            "\n• Разлок ARB исправлен: 15.10, не 23.09\n"
            "Вернуть всю аналитику в чат: /quiet off")


def check_trailing(cfg, prices, state):
    alerts = []
    for sym, tr in list(state.get("trail", {}).items()):
        if tr.get("auto") and not ladder_complete(cfg, sym):
            continue          # лестница не набрана — авто-трейлинг молчит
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
        fails = [x for x in run_regression() if not x[1]]
        if fails:
            print("SELFCHECK FAIL: тест «" + fails[0][0] + "»: " + fails[0][2][:120])
            return 6
        print("SELFCHECK OK " + VERSION)
        return 0
    except Exception as e:
        print("SELFCHECK FAIL: " + repr(e)[:200])
        return 5


# ===================== v10.30: БУМАЖНЫЙ ТЕСТ СТРАТЕГИЙ (без денег) =====================
# 6 вариантов из бэктестов 12–17.12.2026. Бот сам ведёт виртуальные сделки по закрытым
# свечам Binance USDT-M (запасной источник — Bybit), раз в день шлёт отчёт. Ничего не торгует.

PAPER_FR_COINS = ["BTC", "ETH", "VIRTUAL", "FARTCOIN"]
PAPER_PANIC_COINS = ["BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "ADA", "LINK", "AVAX",
                     "LTC", "DOT", "TRX"]
PAPER_VARIANTS = [
    # id, название, ТФ, старший ТФ, вход, выход, фильтры
    {"id": "v1", "name": "1ч: тренд 4ч + лимитка + трейл ATR + chop",
     "tf": "1h", "htf": "4h", "entry": "limit", "exit": "trail", "f": ["trend", "chop"]},
    {"id": "v2", "name": "4ч: тренд 1д + лимитка + трейл ATR + chop",
     "tf": "4h", "htf": "1d", "entry": "limit", "exit": "trail", "f": ["trend", "chop"]},
    {"id": "v3", "name": "1ч: тренд 4ч + лимитка + трейл, только внутри дневного боковика",
     "tf": "1h", "htf": "4h", "entry": "limit", "exit": "trail", "f": ["trend", "corr"]},
    {"id": "v4", "name": "1ч: голый «третий мудрец» Антона (контроль)",
     "tf": "1h", "htf": None, "entry": "market", "exit": "teeth", "f": []},
    {"id": "v5", "name": "Отскок после паники (12 монет, 1ч, держать 24ч)",
     "tf": "1h", "kind": "panic"},
    {"id": "v6", "name": "2Д: «третий мудрец» Антона (как в его тестере)",
     "tf": "2d", "htf": None, "entry": "market", "exit": "teeth", "f": []},
]
PAPER_COST = {"market": 0.0014, "limit": 0.0009}
PAPER_TF_MS = {"1h": 3600000, "4h": 14400000, "1d": 86400000, "2d": 172800000}
PAPER_LIMIT_BARS = 5
PAPER_TRAIL_ATR = 2.5
PAPER_CHOP_MAX = 61.8


def _pp_fetch(sym, tf, limit=300):
    """Закрытые свечи [{t,o,h,l,c}] от старых к новым. Binance fapi → Bybit linear."""
    now = int(time.time() * 1000)
    ms = PAPER_TF_MS[tf]
    out, src = None, None
    try:
        q = urllib.parse.urlencode({"symbol": sym + "USDT", "interval": tf, "limit": limit})
        d = _get("https://fapi.binance.com/fapi/v1/klines?" + q, timeout=15)
        out = [{"t": int(x[0]), "o": float(x[1]), "h": float(x[2]), "l": float(x[3]),
                "c": float(x[4])} for x in d]
        src = "binance"
    except Exception:
        out = None
    if not out:
        iv = {"1h": "60", "4h": "240", "1d": "D"}[tf]
        q = urllib.parse.urlencode({"category": "linear", "symbol": sym + "USDT",
                                    "interval": iv, "limit": min(limit, 1000)})
        d = _get("https://api.bybit.com/v5/market/kline?" + q, timeout=15)
        rows = (d.get("result") or {}).get("list") or []
        out = [{"t": int(x[0]), "o": float(x[1]), "h": float(x[2]), "l": float(x[3]),
                "c": float(x[4])} for x in rows]
        out.sort(key=lambda z: z["t"])
        src = "bybit"
    out = [x for x in out if x["t"] + ms <= now]
    return out, src


def _pp_2d(daily):
    """Двухдневные свечи из дневных (пары по номеру дня от 1970-01-01)."""
    out, cur = [], None
    for x in daily:
        day = x["t"] // 86400000
        if day % 2 == 0:
            cur = dict(x)
        elif cur is not None and day == cur["t"] // 86400000 + 1:
            cur["h"] = max(cur["h"], x["h"]); cur["l"] = min(cur["l"], x["l"])
            cur["c"] = x["c"]
            out.append(cur)
            cur = None
        else:
            cur = None
    return out


def _pp_smma(v, n):
    out, s = [None] * len(v), None
    for i in range(len(v)):
        if i == n - 1:
            s = sum(v[:n]) / n
        elif i >= n:
            s = (s * (n - 1) + v[i]) / n
        out[i] = s
    return out


def _pp_shift(v, k):
    return [None] * k + v[:len(v) - k] if k else list(v)


def _pp_alligator(cs):
    med = [(x["h"] + x["l"]) / 2 for x in cs]
    jaw = _pp_shift(_pp_smma(med, 13), 8)
    teeth = _pp_shift(_pp_smma(med, 8), 5)
    lips = _pp_shift(_pp_smma(med, 5), 3)
    return jaw, teeth, lips


def _pp_chop(cs, n=14):
    out = [None] * len(cs)
    tr = []
    for i, x in enumerate(cs):
        pc = cs[i - 1]["c"] if i else x["c"]
        tr.append(max(x["h"] - x["l"], abs(x["h"] - pc), abs(x["l"] - pc)))
    for i in range(n, len(cs)):
        hh = max(x["h"] for x in cs[i - n + 1:i + 1])
        ll = min(x["l"] for x in cs[i - n + 1:i + 1])
        if hh > ll:
            out[i] = 100 * math.log10(sum(tr[i - n + 1:i + 1]) / (hh - ll)) / math.log10(n)
    return out


def _pp_htf_dir(htf, t_close):
    """Направление Аллигатора старшего ТФ по последней ЗАКРЫТОЙ к моменту t_close свече."""
    if not htf:
        return None
    cs, ms = htf
    k = -1
    for i in range(len(cs)):
        if cs[i]["t"] + ms <= t_close:
            k = i
    if k < 0:
        return None
    jaw, teeth, lips = _pp_alligator(cs[:k + 1])
    j, te, li = jaw[k], teeth[k], lips[k]
    if None in (j, te, li):
        return None
    if li > te > j:
        return "long"
    if li < te < j:
        return "short"
    return None


def _pp_corr_ok(daily, t_close, price):
    """Цена внутри активного дневного боковика (детектор бота, W=30 k=0.5)."""
    cs = [x for x in daily if x["t"] + 86400000 <= t_close]
    try:
        r = detect_corridor(cs)
    except Exception:
        return False
    a = (r or {}).get("active")
    return bool(a and a["bot"] <= price <= a["top"])


def _pp_r(side, entry, exit_, stop0, cost):
    risk = abs(entry - stop0)
    if risk <= 0:
        return 0.0
    g = (exit_ - entry) if side == "long" else (entry - exit_)
    return round((g - cost * entry) / risk, 3)


def _pp_fractal_run(cs, var, htf, daily, st, last_t, trades, sym):
    """Прогон стратегии «третий мудрец» по новым закрытым свечам (t > last_t).
    Фракталы и их «расход» пересчитываются по всему окну — состояние не нужно.
    Позиция и отложенная лимитка — в st."""
    n = len(cs)
    if n < 40:
        return last_t
    ms = PAPER_TF_MS[var["tf"]]
    jaw, teeth, lips = _pp_alligator(cs)
    atr = _atr_series(cs)
    chop = _pp_chop(cs) if "chop" in var["f"] else None
    H = [x["h"] for x in cs]; L = [x["l"] for x in cs]; C = [x["c"] for x in cs]
    up = dn = None                     # активные (непробитые) уровни фракталов
    for i in range(4, n):
        # фрактал с центром j = i-2 подтверждается закрытием свечи i
        j = i - 2
        te = teeth[j]
        if te is not None:
            if H[j] > max(H[j - 2], H[j - 1], H[j + 1], H[j + 2]) and H[j] > te:
                up = {"lvl": H[j], "stop": L[j], "t": cs[j]["t"]}
            if L[j] < min(L[j - 2], L[j - 1], L[j + 1], L[j + 2]) and L[j] < te:
                dn = {"lvl": L[j], "stop": H[j], "t": cs[j]["t"]}
        live = cs[i]["t"] > last_t
        x = cs[i]
        tc = x["t"] + ms
        if live:
            # 1) отложенная лимитка
            pd = st.get("pend")
            if pd and not st.get("pos"):
                hit = (x["l"] <= pd["lvl"]) if pd["side"] == "long" else (x["h"] >= pd["lvl"])
                if hit:
                    st["pos"] = {"side": pd["side"], "entry": pd["lvl"], "stop0": pd["stop"],
                                 "stop": pd["stop"], "t": x["t"], "fb": x["t"], "fr": pd["fr"],
                                 "cost": PAPER_COST["limit"]}
                    st["pend"] = None
                elif x["t"] >= pd["exp"]:
                    st["pend"] = None
            # 2) ведение позиции
            p = st.get("pos")
            if p:
                ex = None
                if p["side"] == "long" and x["l"] <= p["stop"]:
                    ex = min(x["o"], p["stop"]) if x["t"] != p.get("fb") else p["stop"]
                elif p["side"] == "short" and x["h"] >= p["stop"]:
                    ex = max(x["o"], p["stop"]) if x["t"] != p.get("fb") else p["stop"]
                elif var["exit"] == "teeth" and teeth[i] is not None and (
                        (p["side"] == "long" and x["c"] < teeth[i]) or
                        (p["side"] == "short" and x["c"] > teeth[i])):
                    ex = x["c"]
                if ex is not None:
                    trades.append({"sym": sym, "side": p["side"], "in_t": p["t"], "out_t": tc,
                                   "entry": _sig(p["entry"], 6), "exit": _sig(ex, 6),
                                   "r": _pp_r(p["side"], p["entry"], ex, p["stop0"], p["cost"])})
                    st["pos"] = None
                elif var["exit"] == "trail":
                    if p["side"] == "long":
                        p["stop"] = max(p["stop"], x["c"] - PAPER_TRAIL_ATR * atr[i])
                    else:
                        p["stop"] = min(p["stop"], x["c"] + PAPER_TRAIL_ATR * atr[i])
        # 3) пробой уровня фрактала закрытием (уровень расходуется в любом случае)
        sig = None
        if up and x["c"] > up["lvl"] and up["t"] < x["t"]:
            sig, fr = "long", up
            up = None
        elif dn and x["c"] < dn["lvl"] and dn["t"] < x["t"]:
            sig, fr = "short", dn
            dn = None
        if not (sig and live) or st.get("pos") or st.get("pend"):
            continue
        if "trend" in var["f"] and _pp_htf_dir(htf, tc) != sig:
            continue
        if chop is not None and (chop[i] is None or chop[i] >= PAPER_CHOP_MAX):
            continue
        if "corr" in var["f"] and not _pp_corr_ok(daily, tc, x["c"]):
            continue
        if (sig == "long" and fr["stop"] >= fr["lvl"]) or (sig == "short" and fr["stop"] <= fr["lvl"]):
            continue
        if var["entry"] == "market":
            if (sig == "long" and fr["stop"] >= x["c"]) or (sig == "short" and fr["stop"] <= x["c"]):
                continue
            st["pos"] = {"side": sig, "entry": x["c"], "stop0": fr["stop"], "stop": fr["stop"],
                         "t": x["t"] + ms, "fr": fr["t"], "cost": PAPER_COST["market"]}
        else:
            st["pend"] = {"side": sig, "lvl": fr["lvl"], "stop": fr["stop"], "fr": fr["t"],
                          "exp": x["t"] + PAPER_LIMIT_BARS * ms}
    return cs[-1]["t"]


def _pp_panic_run(cs, st, last_t, trades, sym):
    n = len(cs)
    if n < 175:
        return last_t
    C = [x["c"] for x in cs]
    R = [None] + [C[i] / C[i - 1] - 1 for i in range(1, n)]
    for i in range(170, n):
        x = cs[i]
        if x["t"] <= last_t:
            continue
        tc = x["t"] + 3600000
        p = st.get("pos")
        if p:
            ex = None
            if x["l"] <= p["entry"] * 0.8:
                ex = min(x["o"], p["entry"] * 0.8)
            elif tc >= p["t"] + 24 * 3600000:
                ex = x["c"]
            if ex is not None:
                pct = (ex / p["entry"] - 1 - PAPER_COST["market"]) * 100
                trades.append({"sym": sym, "side": "long", "in_t": p["t"], "out_t": tc,
                               "entry": _sig(p["entry"], 6), "exit": _sig(ex, 6),
                               "pct": round(pct, 2)})
                st["pos"] = None
            continue
        w = R[i - 167:i + 1]
        m = sum(w) / len(w)
        sd = math.sqrt(sum((v - m) ** 2 for v in w) / (len(w) - 1))
        if sd > 0 and R[i] < -5 * sd:
            st["pos"] = {"side": "long", "entry": x["c"], "t": tc, "z": round(R[i] / sd, 1)}
    return cs[-1]["t"]


def paper_tick(cfg, state, force=False, fetch=None):
    """Раз в час (на 2-й минуте после закрытия часа) прогоняет все варианты по новым свечам."""
    pc = cfg.get("paper", {"on": True})
    if not pc.get("on", True):
        return []
    P = state.setdefault("paper", {"start": int(time.time()), "v": {}, "src": {}, "err": {}})
    now = time.time()
    hour = int(now // 3600)
    if not force and (P.get("hour") == hour or (now % 3600) < 120):
        return []
    P["hour"] = hour
    fetch = fetch or _pp_fetch
    cache = {}

    def get(sym, tf):
        key = sym + "_" + tf
        if key not in cache:
            try:
                if tf == "2d":
                    d, _ = get(sym, "1d")
                    cache[key] = (_pp_2d(d), "")
                else:
                    cs, src = fetch(sym, tf, 300 if tf != "1d" else 400)
                    cache[key] = (cs, src)
                    P["src"][sym] = src
                    P["err"].pop(key, None)
            except Exception as e:
                cache[key] = ([], "")
                P["err"][key] = str(e)[:120]
        return cache[key]

    for var in PAPER_VARIANTS:
        V = P["v"].setdefault(var["id"], {"coins": {}, "trades": []})
        coins = PAPER_PANIC_COINS if var.get("kind") == "panic" else PAPER_FR_COINS
        for sym in coins:
            cs, _ = get(sym, var["tf"])
            if not cs:
                continue
            st = V["coins"].setdefault(sym, {"last": None, "pos": None, "pend": None})
            if st["last"] is None:               # честный старт: без прогона по истории
                st["last"] = cs[-1]["t"]
                continue
            if cs[-1]["t"] <= st["last"]:
                continue
            if var.get("kind") == "panic":
                st["last"] = _pp_panic_run(cs, st, st["last"], V["trades"], sym)
            else:
                htf = None
                if var.get("htf"):
                    hc, _ = get(sym, var["htf"])
                    htf = (hc, PAPER_TF_MS[var["htf"]]) if hc else None
                daily = get(sym, "1d")[0] if "corr" in var["f"] else None
                st["last"] = _pp_fractal_run(cs, var, htf, daily, st, st["last"],
                                             V["trades"], sym)
        V["trades"] = V["trades"][-2000:]
    save_json(STATE_FILE, state)
    return []


def _pp_stats(var, tr):
    if var.get("kind") == "panic":
        v = [t["pct"] for t in tr]
        if not v:
            return "сделок нет"
        w = sum(1 for x in v if x > 0)
        return (str(len(v)) + " сд., в плюс " + str(round(100 * w / len(v))) + "%, в среднем " +
                ("%+.2f" % (sum(v) / len(v))) + "% на сделку, сумма " + ("%+.1f" % sum(v)) + "%")
    v = [t["r"] for t in tr]
    if not v:
        return "сделок нет"
    w = sum(1 for x in v if x > 0)
    return (str(len(v)) + " сд., в плюс " + str(round(100 * w / len(v))) + "%, итог " +
            ("%+.1f" % sum(v)) + "R, в среднем " + ("%+.2f" % (sum(v) / len(v))) + "R")


def _pp_tstr(var, t):
    res = ("%+.2f%%" % t["pct"]) if "pct" in t else ("%+.2fR" % t["r"])
    return (t["sym"] + " " + ("лонг" if t["side"] == "long" else "шорт") + " " +
            fmt(t["entry"]) + "→" + fmt(t["exit"]) + " " + res)


def paper_report(cfg, state, since=None):
    P = state.get("paper")
    if not P or not P.get("v"):
        return "\U0001F4DD Бумажный тест ещё не стартовал — первые данные через час."
    since = since if since is not None else P.get("rep_t", P.get("start", 0)) * 1000
    days = max(0, int((time.time() - P.get("start", time.time())) // 86400))
    out = ["\U0001F4DD <b>БУМАЖНЫЙ ТЕСТ</b> (без денег), день " + str(days + 1) +
           ", старт " + datetime.fromtimestamp(P.get("start", 0), timezone.utc).strftime("%d.%m")]
    for var in PAPER_VARIANTS:
        V = P["v"].get(var["id"]) or {"coins": {}, "trades": []}
        tr = V["trades"]
        new = [t for t in tr if t["out_t"] > since]
        out.append("\n<b>" + var["id"].upper() + ". " + var["name"] + "</b>")
        out.append("Всего: " + _pp_stats(var, tr))
        if new:
            out.append("За сутки закрыто " + str(len(new)) + ": " +
                       "; ".join(_pp_tstr(var, t) for t in new[-6:]) +
                       (" …" if len(new) > 6 else ""))
        op = []
        for sym, st in sorted(V["coins"].items()):
            p = st.get("pos")
            if p:
                op.append(sym + " " + ("лонг" if p["side"] == "long" else "шорт") + " от " +
                          fmt(_sig(p["entry"], 6)))
            elif st.get("pend"):
                op.append(sym + " ждёт лимитку " + fmt(_sig(st["pend"]["lvl"], 6)))
        if op:
            out.append("Открыто: " + ", ".join(op))
    if P.get("err"):
        out.append("\n\u26A0\uFE0F Нет данных: " + ", ".join(sorted(P["err"]))[:300])
    out.append("\nРеальные деньги — только после ≥40 сделок по варианту и плюса на них. "
               "Подробно: /paper")
    return "\n".join(out)


def maybe_paper_report(cfg, state):
    """Ежедневный отчёт в 08:00 UTC (09:00 Андорра)."""
    P = state.get("paper")
    if not P:
        return None
    hh = int(cfg.get("paper", {}).get("report_hour_utc", 8))
    now = datetime.now(timezone.utc)
    day = now.strftime("%Y-%m-%d")
    if now.hour < hh or P.get("rep_day") == day:
        return None
    if time.time() - P.get("start", 0) < 6 * 3600:
        P["rep_day"] = day
        return None
    txt = paper_report(cfg, state)
    P["rep_day"] = day
    P["rep_t"] = int(time.time())
    save_json(STATE_FILE, state)
    return txt


def cmd_paper(cfg, state, a):
    pc = cfg.setdefault("paper", {"on": True})
    if a and a[0].lower() in ("on", "off"):
        pc["on"] = a[0].lower() == "on"
        save_json(CONFIG_FILE, cfg)
        return "Бумажный тест " + ("включён" if pc["on"] else "выключен (данные сохранены)")
    if a and a[0].lower() == "reset":
        state.pop("paper", None)
        save_json(STATE_FILE, state)
        return "Бумажный тест обнулён, старт заново со следующего часа"
    if a and a[0].lower() in [v["id"] for v in PAPER_VARIANTS]:
        var = [v for v in PAPER_VARIANTS if v["id"] == a[0].lower()][0]
        tr = ((state.get("paper") or {}).get("v", {}).get(var["id"]) or {}).get("trades", [])
        lines = ["<b>" + var["id"].upper() + ". " + var["name"] + "</b>", _pp_stats(var, tr)]
        for t in tr[-15:]:
            lines.append(datetime.fromtimestamp(t["out_t"] / 1000, timezone.utc)
                         .strftime("%d.%m %H:%M") + " " + _pp_tstr(var, t))
        return "\n".join(lines)
    P = state.get("paper") or {}
    return paper_report(cfg, state, since=(P.get("rep_t") or P.get("start", 0)) * 1000) + \
        "\n\nПо варианту: /paper v1 … /paper v6. Выключить: /paper off"
# =================== /БУМАЖНЫЙ ТЕСТ ===================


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
            _cycle_sync(state)
            for a in daily_recompute(cfg, state):
                if not _quiet(cfg):
                    send(cfg, a)
            za = state.get("market", {}).get("cycle", {}).pop("zone_alert", None)
            if za:
                send(cfg, za)               # смена зоны цикла — шлём и в тихом режиме
                save_json(STATE_FILE, state)
            mig = migrate_74(cfg, state, prices)
            if mig:
                send(cfg, mig, keyboard=True)
            mig = migrate_90(cfg, state, prices)
            if mig:
                send(cfg, mig, keyboard=True)
            mig = migrate_91(cfg, state, prices)
            if mig:
                send(cfg, mig)
            mig = migrate_94(cfg, state, prices)
            if mig:
                send(cfg, mig)
            mig = migrate_95(cfg, state, prices)
            if mig:
                send(cfg, mig)
            mig = migrate_96(cfg, state, prices)
            if mig:
                send(cfg, mig)
            mig = migrate_97(cfg, state, prices)
            if mig:
                send(cfg, mig)
            mig = migrate_98(cfg, state, prices)
            if mig:
                send(cfg, mig)
            mig = migrate_99(cfg, state, prices)
            if mig:
                send(cfg, mig)
            mig = migrate_100(cfg, state, prices)
            if mig:
                send(cfg, mig)
            mig = migrate_101(cfg, state, prices)
            if mig:
                send(cfg, mig)
            mig = migrate_105(cfg, state, prices)
            if mig:
                send(cfg, mig)
            mig = migrate_107(cfg, state, prices)
            if mig:
                send(cfg, mig)
            mig = migrate_109(cfg, state, prices)
            if mig:
                send(cfg, mig)
            mig = migrate_113(cfg, state, prices)
            if mig:
                send(cfg, mig, keyboard=True)
            mig = migrate_119(cfg, state, prices)
            if mig:
                send(cfg, mig, keyboard=True)
            maybe_snapshot(cfg, state, prices)
            drift = check_level_drift(cfg, state, prices)
            if _quiet(cfg) and drift:
                cmd_levels_apply(cfg, state, True)     # уровни обновляем молча
                drift = []
            pos = positioning_check(cfg, state)
            if _quiet(cfg):
                pos = []
            for a in check_levels(cfg, prices, state, now) + \
                    check_ladders(cfg, prices, state, now) + \
                    check_trailing(cfg, prices, state) + \
                    auto_trail_arm(cfg, state, prices) + \
                    check_weekly_break(cfg, prices, state) + \
                    check_mm_tp(cfg, state, prices) + \
                    drift + pos + \
                    swing_check(cfg, state, prices):
                print("[ALERT]", a)
                send(cfg, a)
            poll_commands(cfg, state, prices)
            try:
                tracker_tick(cfg, state, prices)
            except Exception as e:
                print("[tracker]", e, flush=True)
            d = maybe_digest(cfg, state, prices)
            if d and not _quiet(cfg):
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
            if lv and _quiet(cfg):
                cmd_levels_apply(cfg, state, True)
                send(cfg, "\U0001F4C8 Недельный пересчёт уровней применён. Посмотреть: /levels")
            elif lv:
                send(cfg, lv)
            pw = probation_watch(cfg, state)
            if pw:
                send(cfg, pw)
            check_update(cfg, state)
            hc = maybe_health(cfg, state, prices)
            if hc:
                send(cfg, hc)
            for sm in maybe_signals(cfg, state):
                send(cfg, sm)
            try:
                paper_tick(cfg, state)
                pr = maybe_paper_report(cfg, state)
                if pr:
                    send(cfg, pr)
            except Exception as e:
                print("[paper]", e, flush=True)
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
