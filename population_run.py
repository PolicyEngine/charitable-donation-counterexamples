"""Private files for one population run and its downstream analyses."""

import json
import pickle
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile, mkdtemp

DEFAULT_AMOUNTS = (0, 1, 10, 100, 1_000, 10_000)
PRIVATE = Path("private_outputs")
CURRENT = PRIVATE / "current_run.json"


def new_run():
    PRIVATE.mkdir(exist_ok=True)
    return Path(mkdtemp(prefix="run-", dir=PRIVATE.resolve()))


def load_run(run=None):
    if run is None:
        run = PRIVATE / json.loads(CURRENT.read_text())
    run = run.resolve()
    if run.parent != PRIVATE.resolve():
        raise ValueError("Population runs must be under private_outputs")
    return run, json.loads((run / "manifest.json").read_text())


def scenario_paths(run, manifest):
    return {
        float(amount): run / filename
        for amount, filename in manifest["scenarios"].items()
    }


def check_bundle(manifest, bundle):
    expected = manifest["summary"]["provenance"]
    for name in ("bundle_id", "runtime_dataset_sha256"):
        if bundle[name] != expected[name]:
            raise ValueError(f"Population run has a different {name}")


def screen_hits(result):
    candidates = (result["net_gain"] > result["numerical_tolerance"]) & (
        result["added_gift"] > 0
    )
    return candidates, result["delta"]["household_tax"] > 0.02


@contextmanager
def atomic_output(path, mode):
    with NamedTemporaryFile(mode=mode, dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            yield handle
            handle.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def write_json(path, value):
    with atomic_output(path, "w") as handle:
        json.dump(value, handle, indent=2, default=str)
        handle.write("\n")


def read_pickle(path):
    with path.open("rb") as handle:
        return pickle.load(handle)


def save_pickle(path, value):
    with atomic_output(path, "wb") as handle:
        pickle.dump(value, handle, protocol=pickle.HIGHEST_PROTOCOL)
