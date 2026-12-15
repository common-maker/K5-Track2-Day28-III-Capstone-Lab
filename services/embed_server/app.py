from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from .download import load

app = FastAPI()
encoder = load(True)


class Request(BaseModel):
    input: str | list[str]
    model: str = "embed"


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/v1/embeddings")
def embeddings(request: Request):
    texts = [request.input] if isinstance(request.input, str) else request.input
    if not texts or len(texts) > 128:
        raise HTTPException(422, "Expected 1 to 128 texts")
    vectors = list(encoder.embed(texts))
    if any(len(v) != 384 for v in vectors):
        raise HTTPException(500, "Expected 384 dimensions")
    return dict(object="list", model=request.model, usage=dict(prompt_tokens=0, total_tokens=0),
                data=[dict(object="embedding", index=i, embedding=v.tolist()) for i, v in enumerate(vectors)])
