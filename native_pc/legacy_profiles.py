"""Historical lab and emulator manifest options. Excluded from the PC ledger package."""
import hashlib
import json
from pathlib import Path
import re

from native_pc.internal_entry import DEV_BUILD_LABEL_KEY, portable_manifest


ATOMIC_LEDGER_WIRE_KEY = 'atomic_ledger_wire'
ATOMIC_HP_MAIN_KEY = 'atomic_hp_main'
ATOMIC_HP_CORE_KEY = 'atomic_hp_core'
ATOMIC_NOMINAL_RESULT_KEY = 'atomic_nominal_result'
ATOMIC_SHIELD_TOTAL_KEY = 'atomic_shield_total'
ATOMIC_DIAGNOSTICS_KEY = 'atomic_diagnostics'
ATOMIC_SUPPORT_BATCH_KEY = 'atomic_support_batch'
ATOMIC_SUPPORT_BATCH_COLLECTION_ONLY_KEY = 'atomic_support_batch_collection_only'
ATOMIC_SUPPORT_UNIVERSE_SHA256 = 'c0381daa9d685c913c4a30131ffd70cda35b87d5903e559f1f901d78b39eee22'
ATOMIC_SUPPORT_CATALOG = Path(__file__).with_name('atomic_support_catalog.json')


def atomic_ledger_wire(root):
    """Whether this install should run the atomic settlement ledger on the wire.

    The manifest declaration is read only from the portable layout
    (``<install>/metadata/release.json``); an uninstalled source checkout has
    no such file and stays off unless the environment variable opts in.
    """
    import os
    manifest = portable_manifest(Path(root))
    if manifest is not None and (manifest.get(ATOMIC_LEDGER_WIRE_KEY) is True
                                 or manifest.get(ATOMIC_HP_MAIN_KEY) is True):
        return True
    return (os.environ.get('ARKDPS_ATOMIC_LEDGER_WIRE') == '1'
            or os.environ.get('ARKDPS_ATOMIC_HP_MAIN') == '1')



def atomic_hp_main(root):
    """Explicit development capability; ordinary installs stay on v7."""
    import os
    manifest = portable_manifest(Path(root))
    return (manifest is not None and manifest.get(ATOMIC_HP_MAIN_KEY) is True
            or os.environ.get('ARKDPS_ATOMIC_HP_MAIN') == '1')


def atomic_nominal_result(root):
    """Opt into the next nominal proof only in an explicit development context."""
    import os
    manifest = portable_manifest(Path(root))
    requested = (manifest is not None and manifest.get(ATOMIC_NOMINAL_RESULT_KEY) is True
                 or os.environ.get('ARKDPS_ATOMIC_NOMINAL_RESULT') == '1')
    if not requested:
        return False
    if not atomic_hp_main(root):
        raise ValueError('atomic nominal result requires atomic HP main mode')
    if manifest is not None:
        label = manifest.get(DEV_BUILD_LABEL_KEY)
        if type(label) is not str or re.fullmatch(r'[1-9][0-9]{0,8}', label) is None:
            raise ValueError('atomic nominal result requires a labeled development build')
    return True


def atomic_shield_total(root):
    """Enable complete shield proofs only with both development capabilities."""
    import os
    manifest = portable_manifest(Path(root))
    # A packaged v5 profile must not silently install the v6 capture graph
    # due to an environment left over from a diagnostic run.
    if manifest is not None and manifest.get(ATOMIC_HP_CORE_KEY) is True:
        if manifest.get(ATOMIC_SHIELD_TOTAL_KEY) is True:
            raise ValueError('atomic HP core and shield total are mutually exclusive')
        return False
    requested = (manifest is not None and manifest.get(ATOMIC_SHIELD_TOTAL_KEY) is True
                 or os.environ.get('ARKDPS_ATOMIC_SHIELD_TOTAL') == '1')
    if not requested:
        return False
    if not atomic_hp_main(root) or not atomic_nominal_result(root):
        raise ValueError('atomic shield total requires atomic HP main and nominal result modes')
    if manifest is not None:
        label = manifest.get(DEV_BUILD_LABEL_KEY)
        if type(label) is not str or re.fullmatch(r'[1-9][0-9]{0,8}', label) is None:
            raise ValueError('atomic shield total requires a labeled development build')
    return True


def atomic_diagnostics(root):
    """Opt into costly ledger diagnostics independently of business evidence.

    Packaged diagnostics require an explicit development label even when the
    request came from an inherited environment. A source checkout is already a
    development context, but still requires the complete shield capability.
    """
    import os
    manifest = portable_manifest(Path(root))
    if manifest is not None and manifest.get(ATOMIC_HP_CORE_KEY) is True:
        if manifest.get(ATOMIC_DIAGNOSTICS_KEY) is True:
            raise ValueError('atomic HP core and diagnostics are mutually exclusive')
        return False
    requested = (manifest is not None and manifest.get(ATOMIC_DIAGNOSTICS_KEY) is True
                 or os.environ.get('ARKDPS_ATOMIC_DIAGNOSTICS') == '1')
    if not requested:
        return False
    if manifest is not None and ATOMIC_SUPPORT_BATCH_KEY in manifest:
        raise ValueError('atomic support batch forbids extra diagnostics')
    if manifest is not None:
        label = manifest.get(DEV_BUILD_LABEL_KEY)
        if type(label) is not str or re.fullmatch(r'[1-9][0-9]{0,8}', label) is None:
            raise ValueError('atomic diagnostics require a labeled development build')
    if not atomic_shield_total(root):
        raise ValueError('atomic diagnostics require atomic shield total mode')
    return True


def validate_atomic_support_batch(value):
    """Validate a selection against one pinned installed-method inventory.

    Empty selects only the existing 43 common hooks. Selecting all 56 is also
    useful as a collection-only control; neither grants a total certificate.
    """
    if (type(value) is not dict or set(value) != {'version', 'universe_sha256', 'selected_names'}
            or type(value['version']) is not int or value['version'] != 1
            or type(value['universe_sha256']) is not str
            or value['universe_sha256'] != ATOMIC_SUPPORT_UNIVERSE_SHA256):
        raise ValueError('invalid atomic support batch schema or universe')
    rows = json.loads(ATOMIC_SUPPORT_CATALOG.read_text(encoding='utf-8'))
    encoded = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    if hashlib.sha256(encoded).hexdigest() != ATOMIC_SUPPORT_UNIVERSE_SHA256:
        raise ValueError('atomic support catalog fingerprint mismatch')
    names = [row['name'] for row in rows]
    if len(names) != 56 or len(set(names)) != 56:
        raise ValueError('invalid atomic support catalog')
    selected = value['selected_names']
    if (type(selected) is not list or len(selected) > len(names)
            or any(type(name) is not str or name not in names for name in selected)
            or len(set(selected)) != len(selected)
            or selected != [name for name in names if name in selected]):
        raise ValueError('invalid atomic support batch selection or order')
    return dict(version=1, universe_sha256=ATOMIC_SUPPORT_UNIVERSE_SHA256,
                selected_names=list(selected))


def atomic_support_batch(root):
    """Portable-only diagnostic selection; no environment override exists."""
    manifest = portable_manifest(Path(root))
    if manifest is None or ATOMIC_SUPPORT_BATCH_KEY not in manifest:
        if manifest is not None and ATOMIC_SUPPORT_BATCH_COLLECTION_ONLY_KEY in manifest:
            raise ValueError('collection-only marker requires an atomic support batch')
        return None
    label = manifest.get(DEV_BUILD_LABEL_KEY)
    if type(label) is not str or re.fullmatch(r'[1-9][0-9]{0,8}', label) is None:
        raise ValueError('atomic support batch requires a labeled development build')
    if any(manifest.get(key) is not True for key in (
            ATOMIC_HP_MAIN_KEY, ATOMIC_NOMINAL_RESULT_KEY, ATOMIC_SHIELD_TOTAL_KEY)):
        raise ValueError('atomic support batch requires explicit atomic shield development capabilities')
    if manifest.get(ATOMIC_SUPPORT_BATCH_COLLECTION_ONLY_KEY) is not True:
        raise ValueError('atomic support batch must be collection-only')
    if manifest.get(ATOMIC_DIAGNOSTICS_KEY, False) is not False or atomic_diagnostics(root):
        raise ValueError('atomic support batch forbids extra diagnostics')
    return validate_atomic_support_batch(manifest[ATOMIC_SUPPORT_BATCH_KEY])
