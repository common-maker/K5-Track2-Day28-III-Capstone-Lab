from fastembed import TextEmbedding

MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"


def load(offline):
    return TextEmbedding(model_name=MODEL, cache_dir="/models/embed", local_files_only=offline, threads=2)


if __name__ == "__main__":
    assert len(next(load(False).embed(["Tiếng Việt"]))) == 384
