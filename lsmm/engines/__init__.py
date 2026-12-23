from lsmm.engines.bethesda import BethesdaEngine
from lsmm.engines.bg3 import BG3Engine
from lsmm.engines.bepinex import BepInExEngine
from lsmm.engines.modfolder import ModFolderEngine
from lsmm.engines.rimworld import RimWorldEngine
from lsmm.engines.red4 import RED4Engine
from lsmm.engines.reframework import REFrameworkEngine

_REGISTRY: dict[str, type] = {
    "bethesda": BethesdaEngine,
    "bepinex": BepInExEngine,
    "modfolder": ModFolderEngine,
    "rimworld": RimWorldEngine,
    "red4": RED4Engine,
    "bg3": BG3Engine,
    "reframework": REFrameworkEngine,
}


def load_engine(profile: dict):
    name = profile["engine"]
    cls = _REGISTRY.get(name)
    if cls is None:
        raise ValueError(f"Unknown engine: {name!r}. Available: {sorted(_REGISTRY)}")
    return cls(profile)
