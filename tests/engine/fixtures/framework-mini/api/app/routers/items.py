from fastapi import APIRouter, HTTPException

from app.store import STORE

router = APIRouter(prefix="/items", tags=["items"])


@router.post("")
def create_item(name: str) -> dict:
    return {"id": STORE.add(name)}


@router.get("/{item_id}")
def read_item(item_id: int) -> dict:
    name = STORE.get(item_id)
    if name is None:
        raise HTTPException(status_code=404)
    return {"id": item_id, "name": name}
