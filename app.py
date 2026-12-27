"""Twiggy web API (FastAPI). Run:  uvicorn app:app --reload   then open /docs"""
import json
from pathlib import Path
from typing import List, Optional
from fastapi import Depends, FastAPI, Header
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel
import contextlib
import traceback
import agent
import commerce as c
from mcp_server import mcp, with_bearer_auth

c.setup()
mcp_app = mcp.streamable_http_app()      # must be created before the lifespan below


@contextlib.asynccontextmanager
async def lifespan(_):
    async with mcp.session_manager.run():   # starts the MCP engine
        yield


app = FastAPI(title="Twiggy Commerce API", lifespan=lifespan)


@app.exception_handler(c.CommerceError)
def on_error(_, e: c.CommerceError):
    code = 401 if e.code == "UNAUTHORIZED" else 400
    return JSONResponse({"error": e.code, "message": e.message}, status_code=code)


def current_user(authorization: str = Header(default="")):
    return c.user_by_token(authorization.removeprefix("Bearer ").strip())


class Profile(BaseModel):
    diet: Optional[str] = None
    allergens: Optional[List[str]] = None
    city: Optional[str] = None
    address: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None
    budget: Optional[int] = None


class Signup(Profile):
    email: str
    password: str


class Login(BaseModel):
    email: str
    password: str


class CartAdd(BaseModel):
    dish_id: str
    quantity: int = 1
    replace: bool = False
    clear_existing: bool = False


class Place(BaseModel):
    confirmation_id: str
    confirm_high_value: bool = False


@app.post("/api/signup")
def signup(b: Signup):
    return {"token": c.create_user(b.email, b.password, b.model_dump(exclude={"email", "password"}))}


@app.post("/api/login")
def login(b: Login):
    return {"token": c.login(b.email, b.password)}


@app.post("/api/eval/token")          # required by the contest's automated tests
def eval_token(profile: Profile):
    import secrets
    email = f"eval-{secrets.token_hex(6)}@eval.local"
    return {"token": c.create_user(email, secrets.token_hex(8), profile.model_dump())}


@app.get("/api/me")
def me(u=Depends(current_user)):
    return c.public_user(u)


@app.put("/api/me")
def update_me(b: Profile, u=Depends(current_user)):
    return c.update_profile(u, b.model_dump())


@app.get("/api/restaurants")
def restaurants(cuisine: str = None, veg_only: bool = False, max_price: int = None,
                min_rating: float = None, max_eta: int = None, min_spice: int = None,
                max_spice: int = None, query: str = None, u=Depends(current_user)):
    return c.search_restaurants(u, cuisine, veg_only, max_price, min_rating, max_eta,
                                min_spice, max_spice, query)


@app.get("/api/restaurants/{rid}/menu")
def menu(rid: str, u=Depends(current_user)):
    return c.get_menu(u, rid)


@app.get("/api/cart")
def cart(u=Depends(current_user)):
    return c.view_cart(u)


@app.post("/api/cart")
def cart_add(b: CartAdd, u=Depends(current_user)):
    return c.add_to_cart(u, b.dish_id, b.quantity, b.replace, b.clear_existing)


@app.post("/api/orders/preview")
def preview(u=Depends(current_user)):
    return c.preview_order(u)


@app.post("/api/orders")
def place(b: Place, u=Depends(current_user)):
    return c.place_order(u, b.confirmation_id, b.confirm_high_value)


@app.get("/api/orders/{oid}")
def track(oid: str, u=Depends(current_user)):
    return c.track_order(u, oid)


@app.post("/api/orders/{oid}/cancel")
def cancel(oid: str, u=Depends(current_user)):
    return c.cancel_order(u, oid)


class ChatIn(BaseModel):
    message: str


@app.post("/api/chat")
async def chat(b: ChatIn, u=Depends(current_user)):
    """Streams Genie's reply as server-sent events (one JSON event per line)."""
    session = agent.get_session(u["token"])

    async def events():
        try:
            async for ev in agent.run_turn(u, session, b.message[:2000]):
                yield f"data: {json.dumps(ev)}\n\n"
        except Exception as e:
            traceback.print_exc()        # show the real error in the terminal / Render logs
            msg = f"The AI service failed: {type(e).__name__}. Check LLM_API_KEY and LLM_MODEL."
            yield f"data: {json.dumps({'type': 'error', 'message': msg})}\n\n"
    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/chat/reset")
def chat_reset(u=Depends(current_user)):
    agent.SESSIONS.pop(u["token"], None)
    return {"ok": True}


@app.get("/")
def home():
    return FileResponse(Path(__file__).parent / "static" / "index.html")


# MCP lives at /mcp. Mounted LAST so the /api/... URLs above are matched first.
app.mount("/", with_bearer_auth(mcp_app))

