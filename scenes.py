"""قائمة مشاهد Kai البصرية — بلا اعتماد على GTK حتى تُستخدم في الإعدادات والوكيل."""

from __future__ import annotations

# (المعرّف، الاسم، البعد، الوصف القصير)
SCENES: list[tuple[str, str, str, str]] = [
    ("core", "نواة كونية", "3D", "لبّ متوهج وحلقات مدارية وحطام كوني"),
    ("galaxy", "مجرة حلزونية", "3D", "أذرع نجمية تدور حول نواة مضيئة"),
    ("torus", "حلقة طاقة", "3D", "حلقة ثلاثية الأبعاد تنبض مع الصوت"),
    ("globe", "كرة جزيئات", "3D", "شبكة كروية من نقاط ضوئية"),
    ("tunnel", "نفق نجمي", "3D", "حلقات تتقدم نحوك في فضاء عميق"),
    ("helix", "لولب ضوئي", "3D", "خيطان متداخلان يلتفتان حول محورهما"),
    ("terrain", "أفق رقمي", "3D", "شبكة أفق تتقدم مع شمس غاربة"),
    ("orb", "سائل بلازمي", "2D", "كتلة ضوء سائلة تتنفس مع الصوت"),
    ("wave", "موجة صوتية", "2D", "موجات ترددية مرآوية من نطاقات الصوت"),
    ("pulse", "حلقات نبض", "2D", "حلقات متمددة تنطلق من المركز"),
]

SCENE_IDS = [scene[0] for scene in SCENES]
SCENE_NAMES = [scene[1] for scene in SCENES]
SCENE_DIMS = [scene[2] for scene in SCENES]
SCENE_DESCRIPTIONS = [scene[3] for scene in SCENES]
SCENE_LABELS = [f"{name} · {dim}" for _id, name, dim, _desc in SCENES]

_LEGACY = {
    "crystal": "helix",
    "sphere": "globe",
    "ring": "torus",
    "cosmic": "core",
    "bars": "wave",
}


def normalize_scene(value) -> str:
    """يعيد معرّف مشهد صالحاً مع دعم أسماء الإصدارات السابقة."""
    text = str(value or "").strip()
    if text in SCENE_IDS:
        return text
    return _LEGACY.get(text, "core")


def scene_index(value) -> int:
    return SCENE_IDS.index(normalize_scene(value))


def scene_name(value) -> str:
    return SCENE_NAMES[scene_index(value)]


def scene_dim(value) -> str:
    return SCENE_DIMS[scene_index(value)]
