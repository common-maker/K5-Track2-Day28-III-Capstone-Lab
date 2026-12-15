from pathlib import Path
import yaml
from scripts.cli import compose_files

ROOT = Path(__file__).resolve().parents[2]


def load_merged_compose(root=None):
    root = root or ROOT
    result = yaml.safe_load((root / "compose.yaml").read_text(encoding="utf8"))
    for filename in compose_files(root)[1:]:
        for name, svc in yaml.safe_load((root / filename).read_text(encoding="utf8"))["services"].items():
            result["services"].setdefault(name, {}).update(svc)
    return result


def plane_of(service, root=None):
    root = root or ROOT
    for name in compose_files(root):
        if service in yaml.safe_load((root / name).read_text(encoding="utf8"))["services"]:
            return "root" if name == "compose.yaml" else Path(name).stem
    raise KeyError(service)
