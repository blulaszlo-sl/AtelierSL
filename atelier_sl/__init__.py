# SPDX-License-Identifier: GPL-3.0-or-later
"""AtelierSL: Unified Second Life mesh kit normalizer, rigging studio, and DAE exporter."""

import importlib

try:
    import bpy
except ImportError:
    bpy = None

if bpy is not None:
    if "sl_skeleton" in locals():
        importlib.reload(sl_skeleton)
    if "kit_importer" in locals():
        importlib.reload(kit_importer)
    if "pose_tools" in locals():
        importlib.reload(pose_tools)
    if "appearance_sliders" in locals():
        importlib.reload(appearance_sliders)
    if "rig_display" in locals():
        importlib.reload(rig_display)
    if "body_library" in locals():
        importlib.reload(body_library)
    if "garment_importer" in locals():
        importlib.reload(garment_importer)
    if "garment_prep" in locals():
        importlib.reload(garment_prep)
    if "rigging_tools" in locals():
        importlib.reload(rigging_tools)
    if "sl_prep" in locals():
        importlib.reload(sl_prep)
    if "sl_dae_exporter" in locals():
        importlib.reload(sl_dae_exporter)
    if "ui" in locals():
        importlib.reload(ui)

    from . import sl_skeleton
    from . import kit_importer
    from . import pose_tools
    from . import appearance_sliders
    from . import rig_display
    from . import body_library
    from . import garment_importer
    from . import garment_prep
    from . import rigging_tools
    from . import sl_prep
    from . import sl_dae_exporter
    from . import ui

    def register():
        ui.register()

    def unregister():
        ui.unregister()
