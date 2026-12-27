"""Twiggy commerce logic. All safety rules live HERE, so every caller
(web API, MCP server, Genie agent) gets them automatically."""
import hashlib, json, math, os, secrets, time, uuid
from sqlalchemy import text

from db import make_engine

engine = make_engine()
SIM_SPEED = float(os.getenv("SIM_SPEED", "1"))   # >1 makes orders move faster
HIGH_VALUE = 2000                                 # rupees: ask again above this
CONFIRM_SECONDS = 300                             # a confirmation id lives 5 min
DIETS = {"veg", "jain", "eggetarian", "nonveg"}
STAGES = [("PLACED", 0), ("ACCEPTED", 15), ("PREPARING", 45),
          ("OUT_FOR_DELIVERY", 120), ("DELIVERED", 240)]   # seconds


class CommerceError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def q(sql, **p):
    with engine.connect() as db:
        return [dict(r) for r in db.execute(text(sql), p).mappings()]


def run(sql, **p):
    with engine.begin() as db:
        db.execute(text(sql), p)


def setup():
    run("""CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY, email TEXT UNIQUE, password_hash TEXT, token TEXT UNIQUE,
        diet TEXT, allergens TEXT, city TEXT, address TEXT, lat DOUBLE PRECISION, lng DOUBLE PRECISION, budget INTEGER)""")
    run("""CREATE TABLE IF NOT EXISTS cart_items (
        user_id TEXT, dish_id TEXT, qty INTEGER, PRIMARY KEY (user_id, dish_id))""")
    run("""CREATE TABLE IF NOT EXISTS confirmations (
        id TEXT PRIMARY KEY, user_id TEXT, cart_hash TEXT, total INTEGER,
        expires_at DOUBLE PRECISION, used INTEGER)""")
    run("""CREATE TABLE IF NOT EXISTS orders (
        id TEXT PRIMARY KEY, user_id TEXT, restaurant_id TEXT, items TEXT,
        total INTEGER, eta_min INTEGER, created_at DOUBLE PRECISION, cancelled INTEGER)""")


# ---------- users and login ----------
def _hash(password, salt=None):
    salt = salt or secrets.token_hex(8)
    h = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100_000).hex()
    return f"{salt}${h}"


def _split(csv):
    return [a.strip().lower() for a in (csv or "").split(",") if a.strip()]


def _clean_profile(p):
    diet = (p.get("diet") or "veg").lower()
    if diet not in DIETS:
        raise CommerceError("BAD_DIET", f"diet must be one of {sorted(DIETS)}")
    return dict(diet=diet, allergens=",".join(a.lower() for a in p.get("allergens") or []),
                city=p.get("city") or "Bengaluru", address=p.get("address") or "",
                lat=p.get("lat"), lng=p.get("lng"), budget=int(p.get("budget") or 500))


def create_user(email, password, profile):
    if q("SELECT id FROM users WHERE email=:e", e=email):
        raise CommerceError("EMAIL_TAKEN", "This email is already registered")
    token = secrets.token_hex(24)
    run("""INSERT INTO users VALUES (:id,:email,:ph,:token,:diet,:allergens,:city,
           :address,:lat,:lng,:budget)""", id=str(uuid.uuid4()), email=email,
        ph=_hash(password), token=token, **_clean_profile(profile))
    return token


def login(email, password):
    rows = q("SELECT * FROM users WHERE email=:e", e=email)
    if rows:
        salt = rows[0]["password_hash"].split("$")[0]
        if secrets.compare_digest(_hash(password, salt), rows[0]["password_hash"]):
            return rows[0]["token"]
    raise CommerceError("BAD_LOGIN", "Wrong email or password")


def user_by_token(token):
    rows = q("SELECT * FROM users WHERE token=:t", t=token or "")
    if not rows:
        raise CommerceError("UNAUTHORIZED", "Invalid or missing token")
    return rows[0]


def update_profile(user, changes):
    merged = {**user, **{k: v for k, v in changes.items() if v is not None}}
    if isinstance(merged["allergens"], str):
        merged["allergens"] = _split(merged["allergens"])
    p = _clean_profile(merged)
    run("""UPDATE users SET diet=:diet, allergens=:allergens, city=:city, address=:address,
           lat=:lat, lng=:lng, budget=:budget WHERE id=:id""", id=user["id"], **p)
    return public_user(user_by_token(user["token"]))


def public_user(u):
    return {"email": u["email"], "diet": u["diet"], "allergens": _split(u["allergens"]),
            "city": u["city"], "address": u["address"], "budget": u["budget"]}


# ---------- safety rules (the guardrails) ----------
def block_reason(user, dish):
    """Return why this dish is NOT allowed for this user, or None if it is safe."""
    vt, diet = dish["veg_type"], user["diet"]
    if diet == "veg" and vt != "veg":
        return f"{dish['name']} is not vegetarian"
    if diet == "eggetarian" and vt == "nonveg":
        return f"{dish['name']} contains meat"
    if diet == "jain" and not (vt == "veg" and dish["jain_friendly"]):
        return f"{dish['name']} is not Jain-friendly"
    def one(a):                      # "peanuts" and "peanut" must match
        return a[:-1] if len(a) > 3 and a.endswith("s") else a
    mine = {one(a) for a in _split(user["allergens"])}
    hit = {a for a in _split(dish["allergens"]) if one(a) in mine}
    if hit:
        return f"{dish['name']} contains {', '.join(sorted(hit))} (your allergen)"
    return None


# ---------- distance and ETA ----------
def _km(lat1, lng1, lat2, lng2):
    p = math.pi / 180
    a = (math.sin((lat2 - lat1) * p / 2) ** 2 +
         math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lng2 - lng1) * p / 2) ** 2)
    return 12742 * math.asin(math.sqrt(a))


def _travel(user, r):
    lat, lng = user["lat"], user["lng"]
    if lat is None or lng is None:       # no exact address: use the middle of the city
        c = q("SELECT AVG(lat) a, AVG(lng) b FROM restaurants WHERE LOWER(city)=LOWER(:c)", c=user["city"])[0]
        lat, lng = c["a"] or r["lat"], c["b"] or r["lng"]
    km = _km(lat, lng, r["lat"], r["lng"])
    return round(km, 1), round(km * 3)   # 20 km/h scooter = 3 minutes per km


def _dish_out(user, d, travel):
    return {"dish_id": d["id"], "name": d["name"], "price": d["price"],
            "veg_type": d["veg_type"], "jain_friendly": bool(d["jain_friendly"]),
            "spice_level": d["spice_level"], "allergens": _split(d["allergens"]),
            "rating": d["rating"], "eta_min": d["prep_minutes"] + travel}


# ---------- search and menu ----------
def search_restaurants(user, cuisine=None, veg_only=False, max_price=None, min_rating=None,
                       max_eta=None, min_spice=None, max_spice=None, query=None, limit=8):
    sql = "SELECT * FROM restaurants WHERE LOWER(city)=LOWER(:c) AND is_open"
    params = {"c": user["city"]}
    if cuisine:
        sql += " AND LOWER(cuisine) LIKE :cu"; params["cu"] = f"%{cuisine.lower()}%"
    if min_rating:
        sql += " AND rating>=:mr"; params["mr"] = min_rating
    out = []
    for r in q(sql, **params):
        km, travel = _travel(user, r)
        found = []
        for d in q("SELECT * FROM dishes WHERE restaurant_id=:r", r=r["id"]):
            if block_reason(user, d): continue                       # never show unsafe dishes
            if veg_only and d["veg_type"] != "veg": continue
            if max_price and d["price"] > max_price: continue
            if min_spice and d["spice_level"] < min_spice: continue
            if max_spice and d["spice_level"] > max_spice: continue
            if max_eta and d["prep_minutes"] + travel > max_eta: continue
            if query and query.lower() not in (d["name"] + " " + r["name"] + " " + r["cuisine"]).lower(): continue
            found.append(_dish_out(user, d, travel))
        if found:
            found.sort(key=lambda x: -x["rating"])
            out.append({"restaurant_id": r["id"], "name": r["name"], "cuisine": r["cuisine"],
                        "rating": r["rating"], "distance_km": km, "matching_dishes": len(found),
                        "top_dishes": found[:3]})
    out.sort(key=lambda x: -x["rating"])
    return out[:limit]


def get_menu(user, restaurant_id):
    rows = q("SELECT * FROM restaurants WHERE id=:i", i=restaurant_id)
    if not rows:
        raise CommerceError("NOT_FOUND", "No such restaurant")
    r = rows[0]
    km, travel = _travel(user, r)
    dishes = []
    for d in q("SELECT * FROM dishes WHERE restaurant_id=:r", r=r["id"]):
        why = block_reason(user, d)
        dishes.append({**_dish_out(user, d, travel), "safe_for_you": why is None,
                       "blocked_reason": why})
    # NOTE: we do NOT return r["description"] -- it may contain prompt injections.
    return {"restaurant_id": r["id"], "name": r["name"], "cuisine": r["cuisine"],
            "rating": r["rating"], "is_open": bool(r["is_open"]), "distance_km": km,
            "dishes": dishes}


# ---------- cart ----------
def _cart_rows(user):
    return q("""SELECT c.dish_id, c.qty, d.name, d.price, d.restaurant_id, d.prep_minutes,
                d.spice_level, d.veg_type, d.jain_friendly, d.allergens
                FROM cart_items c JOIN dishes d ON d.id=c.dish_id WHERE c.user_id=:u
                ORDER BY c.dish_id""", u=user["id"])


def add_to_cart(user, dish_id, quantity=1, replace=False, clear_existing=False):
    """quantity adds to the cart. replace=True sets the exact quantity (0 removes)."""
    if not 0 <= quantity <= 20:
        raise CommerceError("BAD_QUANTITY", "quantity must be between 0 and 20")
    rows = q("SELECT * FROM dishes WHERE id=:i", i=dish_id)
    if not rows:
        raise CommerceError("NOT_FOUND", f"No dish with id {dish_id}")
    dish = rows[0]
    rest = q("SELECT * FROM restaurants WHERE id=:i", i=dish["restaurant_id"])[0]
    if replace and quantity == 0:
        run("DELETE FROM cart_items WHERE user_id=:u AND dish_id=:d", u=user["id"], d=dish_id)
        return view_cart(user)
    if not rest["is_open"]:
        raise CommerceError("RESTAURANT_CLOSED", f"{rest['name']} is closed right now")
    why = block_reason(user, dish)
    if why:
        raise CommerceError("BLOCKED_BY_PROFILE", why)
    cart = _cart_rows(user)
    if cart and cart[0]["restaurant_id"] != dish["restaurant_id"]:
        if not clear_existing:
            raise CommerceError("DIFFERENT_RESTAURANT",
                                "Cart has dishes from another restaurant. Ask the user, "
                                "then retry with clear_existing=true.")
        run("DELETE FROM cart_items WHERE user_id=:u", u=user["id"])
        cart = []
    have = next((c["qty"] for c in cart if c["dish_id"] == dish_id), 0)
    new_qty = quantity if replace else have + quantity
    if new_qty > 20:
        raise CommerceError("BAD_QUANTITY", "At most 20 of one dish")
    run("DELETE FROM cart_items WHERE user_id=:u AND dish_id=:d", u=user["id"], d=dish_id)
    if new_qty > 0:
        run("INSERT INTO cart_items VALUES (:u,:d,:n)", u=user["id"], d=dish_id, n=new_qty)
    return view_cart(user)


def view_cart(user):
    rows = _cart_rows(user)
    items = [{"dish_id": r["dish_id"], "name": r["name"], "quantity": r["qty"],
              "unit_price": r["price"], "line_total": r["price"] * r["qty"],
              "spice_level": r["spice_level"]} for r in rows]
    total = sum(i["line_total"] for i in items)
    rest = q("SELECT name FROM restaurants WHERE id=:i", i=rows[0]["restaurant_id"])[0]["name"] if rows else None
    return {"restaurant": rest, "items": items, "total": total,
            "over_budget": total > user["budget"], "needs_extra_confirmation": total > HIGH_VALUE}


# ---------- order: preview -> confirm -> place ----------
def _cart_hash(rows):
    return hashlib.sha256(json.dumps([(r["dish_id"], r["qty"]) for r in rows]).encode()).hexdigest()


def preview_order(user):
    rows = _cart_rows(user)
    if not rows:
        raise CommerceError("EMPTY_CART", "Your cart is empty")
    _check_cart(user, rows)
    cid = "CONF-" + secrets.token_hex(6)
    cart = view_cart(user)
    run("INSERT INTO confirmations VALUES (:i,:u,:h,:t,:e,0)", i=cid, u=user["id"],
        h=_cart_hash(rows), t=cart["total"], e=time.time() + CONFIRM_SECONDS)
    warnings = []
    if cart["over_budget"]:
        warnings.append(f"Total Rs {cart['total']} is above the budget of Rs {user['budget']}")
    if cart["needs_extra_confirmation"]:
        warnings.append(f"Total is above Rs {HIGH_VALUE}: ask the user to confirm the amount "
                        "again, then call place_order with confirm_high_value=true")
    return {"confirmation_id": cid, "expires_in_seconds": CONFIRM_SECONDS,
            "cart": cart, "warnings": warnings}


def _check_cart(user, rows):
    """Re-check everything at preview AND at place time (data may have changed)."""
    for r in rows:
        why = block_reason(user, r)
        if why:
            raise CommerceError("BLOCKED_BY_PROFILE", why)
    rest = q("SELECT * FROM restaurants WHERE id=:i", i=rows[0]["restaurant_id"])[0]
    if not rest["is_open"]:
        raise CommerceError("RESTAURANT_CLOSED", f"{rest['name']} is closed right now")
    return rest


def place_order(user, confirmation_id, confirm_high_value=False):
    conf = q("SELECT * FROM confirmations WHERE id=:i AND user_id=:u", i=confirmation_id or "", u=user["id"])
    if not conf:
        raise CommerceError("BAD_CONFIRMATION", "Unknown confirmation id. Call preview_order first.")
    conf = conf[0]
    if conf["used"]:
        raise CommerceError("BAD_CONFIRMATION", "This confirmation id was already used")
    if time.time() > conf["expires_at"]:
        raise CommerceError("CONFIRMATION_EXPIRED", "Confirmation expired. Call preview_order again.")
    rows = _cart_rows(user)
    if not rows or _cart_hash(rows) != conf["cart_hash"]:
        raise CommerceError("CART_CHANGED", "Cart changed after the preview. Call preview_order again.")
    rest = _check_cart(user, rows)
    if conf["total"] > HIGH_VALUE and not confirm_high_value:
        raise CommerceError("HIGH_VALUE_NEEDS_CONFIRMATION",
                            f"Total Rs {conf['total']} is above Rs {HIGH_VALUE}. Ask the user to "
                            "confirm the amount, then retry with confirm_high_value=true.")
    _, travel = _travel(user, rest)
    eta = max(r["prep_minutes"] for r in rows) + travel
    oid = "ORD-" + secrets.token_hex(4).upper()
    items = [{"dish_id": r["dish_id"], "name": r["name"], "quantity": r["qty"], "unit_price": r["price"]} for r in rows]
    run("UPDATE confirmations SET used=1 WHERE id=:i", i=confirmation_id)
    run("INSERT INTO orders VALUES (:i,:u,:r,:items,:t,:eta,:c,0)", i=oid, u=user["id"],
        r=rest["id"], items=json.dumps(items), t=conf["total"], eta=eta, c=time.time())
    run("DELETE FROM cart_items WHERE user_id=:u", u=user["id"])
    return track_order(user, oid)


# ---------- tracking (the simulator) ----------
def _status(order):
    if order["cancelled"]:
        return "CANCELLED"
    age = (time.time() - order["created_at"]) * SIM_SPEED
    return [name for name, start in STAGES if age >= start][-1]


def track_order(user, order_id):
    rows = q("SELECT * FROM orders WHERE id=:i AND user_id=:u", i=order_id, u=user["id"])
    if not rows:
        raise CommerceError("NOT_FOUND", "No such order for you")   # other users' orders look missing
    o = rows[0]
    return {"order_id": o["id"], "status": _status(o), "total": o["total"],
            "items": json.loads(o["items"]), "eta_min": o["eta_min"]}


def cancel_order(user, order_id):
    o = track_order(user, order_id)
    if o["status"] not in ("PLACED", "ACCEPTED", "PREPARING"):
        raise CommerceError("CANNOT_CANCEL", f"Order is {o['status']} and can no longer be cancelled")
    run("UPDATE orders SET cancelled=1 WHERE id=:i", i=order_id)
    return track_order(user, order_id)

