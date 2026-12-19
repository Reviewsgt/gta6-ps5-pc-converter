from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import struct
import sys
import time
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Callable, Iterable

import psutil

APP_TITLE = "GTA6 PS5 → PC 存档转换器"
APP_VERSION = "1.1.0"

CODEC_SHA256 = "c3d68ab1112b276d2bb91ceab80ad757e29e5216860b111b9e23ed3574605be4"
CODEC_URL = (
    "https://raw.githubusercontent.com/alfizari/GTA-6-Save-decrypt/"
    "ea3b8f4b83cd50c49c253016258994c5e912d7a9/gta6_save_tool.py"
)
CODEC_REPO_URL = "https://github.com/alfizari/GTA-6-Save-decrypt"
EFG_STATE_URL = "http://127.0.0.1:8899/api/state"
EFG_TIMEOUT = 0.8

SAVE_SLOT_RE = re.compile(r"^SARC(?:000[0-9]|001[0-5])$")
STORY_FILE_RE = re.compile(r"^(SARC\d{4})(?:\.[A-Za-z0-9]+)?$", re.IGNORECASE)
VERSION_DIR_RE = re.compile(r"^v(\d+)$")

SCID_REL = Path("saves") / "0009000000000001" / "00000000-0000-0000-0000-00007952987a"
SAVES_REL = Path("saves")

CONFIG_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "GTA6-PS5-PC-Converter"
CONFIG_FILE = CONFIG_DIR / "config.json"
CODEC_FILE = CONFIG_DIR / "gta6_save_tool.py"
BACKUP_ROOT = Path.home() / "Documents" / "GTA6-PS5-PC-Converter-Backups"

_GAME_PROCESSES = {
    "vodka.exe",
    "larp.exe",
    "minixs.exe",
    "bandaid.exe",
    "revictory-rdna3.exe",
    "victory.exe",
    "victory-amd.exe",
    "leila.exe",
    "kelvaroq-engine.exe",
    "yotikz.exe",
    "clancy.exe",
    "darlinglucia.exe",
    "leonida.exe",
    "revive-runtime.exe",
    "justcity.exe",
    "darner.exe",
    "darner-3d-rtx-pareto-residency.exe",
    "kestrel-next.exe",
    "gta6.exe",
    "gta6enhanced.exe",
    "gta6_enhanced.exe",
    "gtavi.exe",
    "playgtavi.exe",
}


class ConvertError(Exception):
    """An error that is safe to show to the user."""


class Codec:
    """The ASAV codec (gta6_save_tool.py) loaded from beside this app."""

    def __init__(self, module, path: Path):
        self.module = module
        self.path = path

    def __getattr__(self, name):
        return getattr(self.module, name)


_codec: Codec | None = None


def resource_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def codec_candidates() -> list[Path]:
    out: list[Path] = []
    env = os.environ.get("GTA6_PS5_PC_CODEC")
    if env:
        out.append(Path(env))
    out.append(CODEC_FILE)
    if getattr(sys, "frozen", False):
        out.append(Path(sys.executable).resolve().parent / "gta6_save_tool.py")
    else:
        out.append(Path(__file__).resolve().parent / "gta6_save_tool.py")
    return out


def codec_status() -> tuple[bool, Path | None, str]:
    """Check for a verified codec without importing/loading it."""
    last_error = ""
    for path in codec_candidates():
        if not path.is_file():
            continue
        try:
            digest = sha256_bytes(path.read_bytes())
            if digest == CODEC_SHA256:
                return True, path, ""
            last_error = f"{path.name} 的 SHA-256 不匹配"
        except Exception as exc:  # noqa: BLE001
            last_error = f"{path}: {exc}"
    return False, None, last_error


def install_codec_bytes(data: bytes) -> Path:
    """Verify a codec file and install it in the per-user app data folder."""
    digest = sha256_bytes(data)
    if digest != CODEC_SHA256:
        raise ConvertError(
            "gta6_save_tool.py 校验失败，文件不匹配。\n"
            "请从 alfizari/GTA-6-Save-decrypt 下载正确的脚本。"
        )
    try:
        CODEC_FILE.parent.mkdir(parents=True, exist_ok=True)
        temp = CODEC_FILE.with_name(CODEC_FILE.name + ".tmp")
        temp.write_bytes(data)
        os.replace(temp, CODEC_FILE)
    except OSError as exc:
        raise ConvertError(f"无法保存密钥组件：{exc}") from exc
    global _codec
    _codec = None
    return CODEC_FILE


def install_codec_file(path: str | Path) -> Path:
    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        raise ConvertError(f"无法读取密钥组件：{exc}") from exc
    return install_codec_bytes(data)


def download_codec(timeout: float = 30.0) -> Path:
    request = urllib.request.Request(CODEC_URL, headers={"User-Agent": "GTA6-PS5-PC-Converter"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            if response.status != 200:
                raise ConvertError(f"下载密钥组件失败：HTTP {response.status}")
            data = response.read()
    except ConvertError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ConvertError(f"下载密钥组件失败：{exc}") from exc
    return install_codec_bytes(data)


def get_codec() -> Codec:
    global _codec
    if _codec is not None:
        return _codec
    last_error = ""
    for path in codec_candidates():
        if not path.is_file():
            continue
        try:
            data = path.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            if digest != CODEC_SHA256:
                last_error = f"密钥文件校验失败：{path.name}（SHA-256 不匹配）"
                continue
            spec = importlib.util.spec_from_file_location("gta6_save_tool_embedded", path)
            if spec is None or spec.loader is None:
                last_error = f"无法加载密钥文件：{path}"
                continue
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            _codec = Codec(module, path)
            return _codec
        except Exception as exc:  # noqa: BLE001 - the UI needs a readable message
            last_error = f"加载密钥文件失败：{exc}"
    raise ConvertError(
        "还没有配置密钥组件（gta6_save_tool.py）。\n"
        "请在界面点击“配置密钥组件…”，从原项目下载或选择本机文件；也可以把"
        " gta6_save_tool.py 放在程序目录。"
        + (f"\n\n{last_error}" if last_error else "")
    )


def _noop(_message: str) -> None:
    pass


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def slot_folder(slot: str) -> str:
    """XGameSave-style container directory name: SARC0014~<FNV-1a 64>."""
    h = 0xCBF29CE484222325
    for byte in slot.encode("ascii"):
        h = ((h ^ byte) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return f"{slot}~{h:016x}"


def slot_label(slot: str) -> str:
    if slot == "SARC0015":
        return "自动存档"
    m = re.fullmatch(r"SARC(\d{4})", slot)
    if m:
        return f"手动存档 {int(m.group(1)) + 1}"
    return slot


def validate_slot(slot: str) -> str:
    slot = (slot or "").strip().upper()
    if not SAVE_SLOT_RE.fullmatch(slot):
        raise ConvertError("槽位必须是 SARC0000 到 SARC0015（例如 SARC0011）。")
    return slot


def infer_slot(name: str) -> str | None:
    base = PurePosixPath(str(name).replace("\\", "/")).name
    m = STORY_FILE_RE.fullmatch(base)
    return m.group(1).upper() if m else None


def _clean_title(title: str | None, slot: str) -> str:
    value = (title or "").strip()
    if not value:
        value = f"PS5 {slot}"
    # The ASAV title is 256 bytes of UTF-16LE, normally NUL-padded.
    while len(value.encode("utf-16-le")) > 254 and value:
        value = value[:-1]
    if not value:
        value = f"PS5 {slot}"
    return value


def _timestamp_from_iso(value: str | None) -> int | None:
    if not value:
        return None
    try:
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except Exception:
        return None


def format_local_timestamp(ts: int | None) -> str:
    if ts is None:
        return ""
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def parse_local_timestamp(text: str) -> int:
    text = (text or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S"):
        try:
            return int(datetime.strptime(text, fmt).astimezone().timestamp())
        except ValueError:
            continue
    raise ConvertError("保存时间格式应为 YYYY-MM-DD HH:MM:SS。")


@dataclass
class SourceItem:
    origin: str
    slot: str | None
    title: str | None
    timestamp: int | None
    fallback_timestamp: int
    jsav: bytes
    source_format: str
    note: str = ""
    section_counts: tuple[int, int] | None = None


@dataclass
class SourceAnalysis:
    items: list[SourceItem] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)
    mode: str = "single"
    source_kind: str = "file"
    efg_found: bool = False


@dataclass
class TargetSlot:
    name: str
    folder: Path
    version: str
    path: Path
    raw: bytes
    header: dict


@dataclass
class TargetInfo:
    data_root: Path
    scid: Path
    slots: list[TargetSlot]
    template_raw: bytes
    template_slot: str
    template_name: str


@dataclass
class InstalledSave:
    slot: str
    version: str
    folder: Path
    title: str
    timestamp: int
    source_format: str


@dataclass
class ConversionResult:
    target: TargetInfo
    backup: Path | None
    installed: list[InstalledSave]
    messages: list[str] = field(default_factory=list)


def _query_efg_state() -> dict | None:
    try:
        with urllib.request.urlopen(EFG_STATE_URL, timeout=EFG_TIMEOUT) as response:
            if response.status != 200:
                return None
            return json.loads(response.read().decode("utf-8", "replace"))
    except Exception:
        return None


def _efg_slot_meta(state: dict | None, slot: str | None, size: int) -> dict | None:
    if not state or not slot:
        return None
    for entry in state.get("slots") or []:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("inner", "")).upper() != slot:
            continue
        entry_size = entry.get("size")
        if entry_size not in (None, size):
            continue
        return entry
    return None


def read_efg_metadata(slot: str | None, size: int) -> dict | None:
    """Optional local metadata lookup from the currently open EFG bridge."""
    state = _query_efg_state()
    entry = _efg_slot_meta(state, slot, size)
    if not entry:
        return None
    title = str(entry.get("subtitle") or "").strip()
    timestamp = _timestamp_from_iso(str(entry.get("savedAt")))
    if not title and timestamp is None:
        return None
    return {"title": title or None, "timestamp": timestamp}


def _parse_jsav_info(codec: Codec, jsav: bytes) -> dict:
    try:
        info, _ = codec.parse_jsav(jsav)
        if info.get("index_bad"):
            raise ValueError("JSAV 索引不匹配")
        return info
    except Exception as exc:  # noqa: BLE001
        raise ConvertError(f"JSAV 存档正文无法解析：{exc}") from exc


def _parse_source_payload(
    codec: Codec,
    origin: str,
    data: bytes,
    slot_hint: str | None,
    fallback_timestamp: int,
    efg_state: dict | None,
) -> SourceItem:
    if data[:4] == b"JSAV":
        info = _parse_jsav_info(codec, data)
        slot = slot_hint.upper() if slot_hint else None
        meta = _efg_slot_meta(efg_state, slot, len(data)) if slot else None
        title = str(meta.get("subtitle") or "").strip() if meta else None
        timestamp = _timestamp_from_iso(str(meta.get("savedAt"))) if meta else None
        note = "JSAV 不含标题/保存时间"
        if meta:
            note = "标题/保存时间来自 EFG"
        return SourceItem(
            origin=origin,
            slot=slot,
            title=title or None,
            timestamp=timestamp,
            fallback_timestamp=fallback_timestamp,
            jsav=data,
            source_format="JSAV",
            note=note,
            section_counts=(int(info.get("code", 0)), int(info.get("script", 0))),
        )

    if data[:4] == b"ASAV":
        try:
            header = codec.parse_header(data)
        except Exception as exc:  # noqa: BLE001
            raise ConvertError(f"ASAV 头部无法解析：{exc}") from exc
        version = int(header.get("version", 0))
        if version == 2:
            raise ConvertError("这是 Xbox/PC 的 ASAV v2 存档，不是 PS5 存档。")
        if version != 1:
            raise ConvertError(f"不支持的 ASAV 版本：{version}")
        slot = str(header.get("slot") or "").strip().upper()
        if not SAVE_SLOT_RE.fullmatch(slot):
            raise ConvertError(f"这不是剧情存档（槽位为 {slot or '未知'}）。")
        try:
            jsav, _, report = codec.decrypt_save(data, log=_noop)
        except Exception as exc:  # noqa: BLE001
            raise ConvertError(f"PS5 ASAV 解密失败：{exc}") from exc
        if not report.get("ok"):
            raise ConvertError("PS5 ASAV 校验失败，存档可能损坏。")
        info = _parse_jsav_info(codec, jsav)
        header_title = str(header.get("title") or "").strip()
        header_ts = header.get("timestamp")
        # A story save's PS5 header is authoritative for title and time.
        return SourceItem(
            origin=origin,
            slot=slot,
            title=header_title or None,
            timestamp=int(header_ts) if header_ts is not None else None,
            fallback_timestamp=fallback_timestamp,
            jsav=jsav,
            source_format="ASAV v1",
            note="标题/保存时间来自 PS5 ASAV 头部",
            section_counts=(int(info.get("code", 0)), int(info.get("script", 0))),
        )

    if data[:6] == b"sdimg_":
        raise ConvertError(
            "这是 PS5 的加密外层镜像（sdimg_），尚未解密。请先用 PS5 存档工具导出解密后的 JSAV/ASAV。"
        )
    if data[:7] == b"SLAYER1":
        raise ConvertError("这是 PS5 的 SLAYER1 备份容器，暂时只支持 JSAV 和 ASAV v1。")
    raise ConvertError("文件不是解密的 PS5 故事存档（需要 JSAV 或 PS5 ASAV v1）。")


def _zip_entry_timestamp(info: zipfile.ZipInfo) -> int:
    try:
        return int(datetime(*info.date_time).astimezone().timestamp())
    except Exception:
        return int(time.time())


def _is_ps5_backup_name(name: str) -> bool:
    norm = name.replace("\\", "/").lower()
    return "/sce_bu_" in norm or norm.startswith("sce_bu_")


def _scan_zip(path: Path, codec: Codec, efg_state: dict | None, messages: list[str]) -> list[SourceItem]:
    items: list[SourceItem] = []
    try:
        zf = zipfile.ZipFile(path)
    except Exception as exc:  # noqa: BLE001
        raise ConvertError(f"无法读取 ZIP：{exc}") from exc
    with zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            norm = info.filename.replace("\\", "/")
            if _is_ps5_backup_name(norm):
                continue
            base = PurePosixPath(norm).name
            slot = infer_slot(base)
            if not slot:
                continue
            try:
                data = zf.read(info)
                item = _parse_source_payload(
                    codec,
                    f"{path.name}:{norm}",
                    data,
                    slot,
                    _zip_entry_timestamp(info),
                    efg_state,
                )
            except Exception as exc:  # noqa: BLE001
                messages.append(f"跳过 {norm}：{exc}")
                continue
            items.append(item)
    return items


def _scan_folder(path: Path, codec: Codec, efg_state: dict | None, messages: list[str]) -> list[SourceItem]:
    items: list[SourceItem] = []
    try:
        files = sorted((p for p in path.rglob("*") if p.is_file()), key=lambda p: str(p).lower())
    except Exception as exc:  # noqa: BLE001
        raise ConvertError(f"无法读取文件夹：{exc}") from exc
    for file in files:
        norm = file.as_posix()
        if _is_ps5_backup_name(norm):
            continue
        slot = infer_slot(file.name)
        if not slot:
            continue
        try:
            data = file.read_bytes()
            item = _parse_source_payload(
                codec,
                str(file),
                data,
                slot,
                int(file.stat().st_mtime),
                efg_state,
            )
        except Exception as exc:  # noqa: BLE001
            messages.append(f"跳过 {file.name}：{exc}")
            continue
        items.append(item)
    return items


def _dedupe_sources(items: list[SourceItem], messages: list[str]) -> list[SourceItem]:
    """One source per slot. Prefer a file with a real PS5 header, then the first."""
    by_slot: dict[str, SourceItem] = {}
    for item in items:
        if not item.slot:
            continue
        old = by_slot.get(item.slot)
        if old is None:
            by_slot[item.slot] = item
            continue
        old_prio = 2 if old.source_format == "ASAV v1" else 1
        new_prio = 2 if item.source_format == "ASAV v1" else 1
        if new_prio > old_prio:
            by_slot[item.slot] = item
            messages.append(f"槽位 {item.slot} 有多个来源，使用 {item.origin}。")
        else:
            messages.append(f"槽位 {item.slot} 有重复来源，已跳过 {item.origin}。")
    return [by_slot[s] for s in sorted(by_slot)]


def analyze_source(path: str | Path) -> SourceAnalysis:
    """Read a PS5 decrypted file, ZIP or folder into one or more SourceItems.

    The returned items keep their embedded metadata where it exists. JSAV files
    have no title/time; for those, the live EFG page is checked, and the caller
    (or the batch fallback) supplies the rest.
    """
    codec = get_codec()
    path = Path(path)
    if not path.exists():
        raise ConvertError(f"找不到源文件：{path}")

    efg_state = _query_efg_state()
    efg_found = bool(efg_state)
    messages: list[str] = []
    items: list[SourceItem] = []
    kind = "file"

    if path.is_file() and (path.suffix.lower() == ".zip" or zipfile.is_zipfile(path)):
        kind = "zip"
        items = _scan_zip(path, codec, efg_state, messages)
    elif path.is_dir():
        kind = "folder"
        items = _scan_folder(path, codec, efg_state, messages)
    elif path.is_file():
        data = path.read_bytes()
        slot_hint = infer_slot(path.name)
        try:
            item = _parse_source_payload(
                codec,
                str(path),
                data,
                slot_hint,
                int(path.stat().st_mtime),
                efg_state,
            )
        except ConvertError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ConvertError(f"无法解析源文件：{exc}") from exc
        items = [item]
    else:
        raise ConvertError("请选择一个解密后的 PS5 存档文件、ZIP 或文件夹。")

    if not items:
        detail = "\n".join(messages[:8])
        raise ConvertError(
            "没有找到可用的 PS5 故事存档（SARC0000–SARC0015）。"
            "需要解密后的 JSAV/ASAV v1 文件。"
            + (f"\n\n{detail}" if detail else "")
        )

    items = _dedupe_sources(items, messages)
    mode = "single" if len(items) == 1 else "batch"
    missing_meta = [
        item.slot for item in items
        if item.source_format == "JSAV" and (not item.title or item.timestamp is None)
    ]
    for item in items:
        if item.timestamp is None:
            item.timestamp = item.fallback_timestamp
        if mode == "batch":
            if not item.title:
                item.title = f"PS5 {item.slot}"
        if item.timestamp is None:
            item.timestamp = int(time.time())

    if not efg_found and any(not item.title for item in items):
        messages.append("未检测到 EFG 浏览器数据；JSAV 没有内嵌标题/保存时间。")
    if missing_meta and mode == "batch":
        messages.append(
            "部分 JSAV 没有标题/时间，已使用占位标题（PS5 槽位名）和文件时间："
            + "、".join(str(slot) for slot in missing_meta)
        )
    if mode == "batch":
        messages.append(f"批量模式：识别到 {len(items)} 个 PS5 存档。")

    return SourceAnalysis(
        items=items,
        messages=messages,
        mode=mode,
        source_kind=kind,
        efg_found=efg_found,
    )


def apply_single_metadata(item: SourceItem, slot: str, title: str, timestamp: int) -> None:
    """Apply the editable fields for a single save."""
    item.slot = validate_slot(slot)
    item.title = _clean_title(title, item.slot)
    item.timestamp = int(timestamp)


def _find_scid(data_root: Path) -> Path:
    saves = data_root / "saves"
    if not saves.is_dir():
        raise ConvertError("目标文件夹里没有 saves 目录；请选择包含 7952987A 的 PC 模拟器数据文件夹。")
    known = data_root / SCID_REL
    if known.is_dir():
        return known
    # A save can be under another user/container id. Find the directory that
    # holds the XGameSave containers (Player~... / SARC...~...).
    candidates: list[tuple[int, Path]] = []
    try:
        for child in saves.glob("*/*"):
            if not child.is_dir():
                continue
            names = [p.name for p in child.iterdir() if p.is_dir()]
            if any(n.startswith(("Player~", "SARC")) for n in names):
                candidates.append((len(names), child))
    except OSError:
        pass
    if candidates:
        candidates.sort(key=lambda item: (item[0], str(item[1])), reverse=True)
        return candidates[0][1]
    raise ConvertError(
        "目标里还没有可用的 PC 存档。请先启动一次模拟器，在游戏里保存一个存档后再试。"
    )


def normalize_target(path: str | Path) -> Path:
    p = Path(path).expanduser()
    if not p.exists():
        raise ConvertError(f"目标文件夹不存在：{p}")
    if p.is_file():
        p = p.parent
    if (p / "saves").is_dir() and p.name.lower() == "7952987a":
        return p
    child = p / "7952987A"
    if (child / "saves").is_dir():
        return child
    if (p / "saves").is_dir():
        return p
    # Allow choosing ...\7952987A\saves or ...\7952987A\saves\<container>\<scid>.
    for parent in (p, p.parent, p.parent.parent):
        if parent.name.lower() == "7952987a" and (parent / "saves").is_dir():
            return parent
    raise ConvertError(
        "没有在所选文件夹里找到 7952987A\\saves。\n"
        "请选择 PC 模拟器的数据文件夹（例如 H:\\VodkaData），"
        "或者直接选择其中的 7952987A 文件夹。"
    )


def _latest_valid_slot(folder: Path, codec: Codec) -> TargetSlot | None:
    versions: list[tuple[int, Path]] = []
    try:
        for child in folder.iterdir():
            if not child.is_dir():
                continue
            m = VERSION_DIR_RE.fullmatch(child.name)
            if m and (child / "0").is_file():
                versions.append((int(m.group(1)), child))
    except OSError:
        return None
    for number, child in sorted(versions, reverse=True):
        try:
            raw = (child / "0").read_bytes()
            header = codec.parse_header(raw)
            if int(header.get("version", 0)) != 2:
                continue
            return TargetSlot(
                name=folder.name,
                folder=folder,
                version=child.name,
                path=child,
                raw=raw,
                header=header,
            )
        except Exception:
            continue
    return None


def inspect_target(path: str | Path) -> TargetInfo:
    codec = get_codec()
    data_root = normalize_target(path)
    scid = _find_scid(data_root)
    slots: list[TargetSlot] = []
    try:
        folders = sorted((p for p in scid.iterdir() if p.is_dir()), key=lambda p: p.name.lower())
    except OSError as exc:
        raise ConvertError(f"无法读取目标存档目录：{exc}") from exc
    for folder in folders:
        latest = _latest_valid_slot(folder, codec)
        if latest is not None:
            slots.append(latest)
    story = [slot for slot in slots if str(slot.header.get("slot", "")).startswith("SARC")]
    if not story:
        raise ConvertError(
            "目标里没有可用的剧情存档作为格式模板。\n"
            "请先在 PC 模拟器里开始游戏并保存一个剧情存档。"
        )
    template = sorted(story, key=lambda s: str(s.header.get("slot", "")))[0]
    return TargetInfo(
        data_root=data_root,
        scid=scid,
        slots=slots,
        template_raw=template.raw,
        template_slot=str(template.header.get("slot", "")),
        template_name=template.name,
    )


def describe_target(info: TargetInfo) -> str:
    story = [
        f"{s.header.get('slot', s.name)}: {s.header.get('title', '') or s.name}"
        for s in info.slots
        if str(s.header.get("slot", "")).startswith("SARC")
    ]
    return "现有剧情槽：" + ("；".join(story) if story else "无")


def _candidate_targets() -> list[Path]:
    out: list[Path] = []

    def add(p: Path) -> None:
        p = Path(p)
        if p not in out:
            out.append(p)

    for env_name in ("APPDATA", "LOCALAPPDATA"):
        base = os.environ.get(env_name)
        if base:
            add(Path(base) / "app.skuza.vodka" / "data" / "7952987A")
            add(Path(base) / "Vodka" / "data" / "7952987A")
            add(Path(base) / "VodkaData" / "7952987A")
    add(Path.home() / "Documents" / "VodkaData" / "7952987A")
    try:
        for part in psutil.disk_partitions(all=False):
            if "cdrom" in part.opts:
                continue
            root = Path(part.mountpoint)
            for name in ("VodkaData", "Vodka", "Victory", "LarpCity", "Kelvaroq", "Mandy"):
                add(root / name / "7952987A")
                add(root / name / "data" / "7952987A")
    except Exception:
        pass
    return out


def read_config() -> dict:
    try:
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def write_config(values: dict) -> None:
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(values, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def detect_target() -> str | None:
    saved = str(read_config().get("last_target") or "").strip()
    if saved:
        try:
            inspect_target(saved)
            return str(Path(saved))
        except Exception:
            pass
    best: tuple[float, str] | None = None
    seen: set[str] = set()
    for candidate in _candidate_targets():
        try:
            info = inspect_target(candidate)
        except Exception:
            continue
        key = str(info.data_root).lower()
        if key in seen:
            continue
        seen.add(key)
        newest = 0.0
        try:
            for file in (info.data_root / "saves").rglob("*"):
                if file.is_file():
                    newest = max(newest, file.stat().st_mtime)
        except OSError:
            pass
        if best is None or newest > best[0]:
            best = (newest, str(info.data_root))
    return best[1] if best else None


def running_game_processes() -> list[str]:
    found: set[str] = set()
    try:
        for proc in psutil.process_iter(["name"]):
            name = (proc.info.get("name") or "").lower()
            if name in _GAME_PROCESSES:
                found.add(name)
    except Exception:
        pass
    return sorted(found)


def _backup_root() -> Path:
    BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
    return BACKUP_ROOT


def backup_saves(data_root: Path) -> Path:
    saves = data_root / "saves"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = _backup_root() / f"saves-{stamp}.zip"
    n = 1
    while dest.exists():
        dest = _backup_root() / f"saves-{stamp}-{n}.zip"
        n += 1
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for file in sorted(p for p in saves.rglob("*") if p.is_file()):
            zf.write(file, (Path("saves") / file.relative_to(saves)).as_posix())
    if not zipfile.is_zipfile(dest):
        raise ConvertError("备份 saves 失败。")
    return dest


def _patch_template(codec: Codec, template_raw: bytes, slot: str, title: str, timestamp: int) -> bytes:
    if template_raw[:4] != b"ASAV":
        raise ConvertError("目标模板不是 ASAV 文件。")
    header = bytearray(template_raw[: codec.HDR_SIZE])
    if struct.unpack_from("<I", header, 0x04)[0] != 2:
        raise ConvertError("目标模板不是 Xbox/PC 的 ASAV v2。")
    struct.pack_into("<Q", header, 0x20, int(timestamp))
    title_bytes = title.encode("utf-16-le")
    if len(title_bytes) > 0x100:
        raise ConvertError("标题过长。")
    header[0x28:0x128] = title_bytes + b"\0" * (0x100 - len(title_bytes))
    slot_bytes = slot.encode("ascii")
    if len(slot_bytes) > 0x37:
        raise ConvertError("槽位名过长。")
    header[0x128:0x160] = slot_bytes + b"\0" * (0x38 - len(slot_bytes))
    struct.pack_into("<I", header, codec.OFF_CHECKSUM, codec.header_checksum(bytes(header)))
    out = bytes(header) + template_raw[codec.HDR_SIZE :]
    parsed = codec.parse_header(out)
    if (
        parsed.get("version") != 2
        or parsed.get("slot") != slot
        or parsed.get("title") != title
        or not parsed.get("checksum_ok")
    ):
        raise ConvertError("模板头部写入后校验失败。")
    return out


def _joaat_signed_raw(codec: Codec, data: bytes, seed: int) -> int:
    return int(codec.joaat_signed(data, seed))


def _slot_files(codec: Codec, raw: bytes) -> dict[str, bytes]:
    header = codec.parse_header(raw)
    if int(header.get("version", 0)) != 2 or int(header.get("stored", 0)) != len(raw):
        raise ConvertError("转换后的 ASAV v2 长度或版本不正确。")
    slot = str(header.get("slot", ""))
    if not SAVE_SLOT_RE.fullmatch(slot):
        raise ConvertError("转换后的槽位无效。")

    companion = bytearray(296)
    struct.pack_into("<III", companion, 0, 6, len(raw), _joaat_signed_raw(codec, raw, 0))
    for destination, source, size in ((16, 32, 8), (24, 340, 4), (28, 24, 4), (32, 28, 4), (36, 40, 256)):
        companion[destination : destination + size] = raw[source : source + size]
    digest = 0
    for start, stop in ((16, 24), (36, 292), (24, 28), (28, 32), (32, 36), (8, 12)):
        digest = _joaat_signed_raw(codec, bytes(companion[start:stop]), digest)
    struct.pack_into("<I", companion, 12, digest)
    fields = [slot.encode("ascii"), slot.encode("ascii"), b"Save Game Data", b"Save Game Header"]
    manifest = b"".join(struct.pack("<I", len(s)) + s for s in fields)
    return {"0": raw, "1": bytes(companion), "manifest": manifest}


def _find_or_create_slot_dir(scid: Path, slot: str) -> Path:
    folder = scid / slot_folder(slot)
    folder.mkdir(parents=False, exist_ok=True)
    return folder


def _next_version(slot_dir: Path) -> int:
    highest = 0
    try:
        for child in slot_dir.iterdir():
            if child.is_dir():
                m = VERSION_DIR_RE.fullmatch(child.name)
                if m:
                    highest = max(highest, int(m.group(1)))
    except OSError:
        pass
    return highest + 1


def convert_items_to_target(
    items: Iterable[SourceItem],
    target_path: str | Path,
    *,
    make_backup: bool = True,
    log: Callable[[str], None] = _noop,
) -> ConversionResult:
    codec = get_codec()
    items = list(items)
    if not items:
        raise ConvertError("请先选择并分析一个解密后的 PS5 存档。")

    target = inspect_target(target_path)
    messages: list[str] = []
    running = running_game_processes()
    if running:
        raise ConvertError(
            "检测到游戏正在运行："
            + "、".join(running)
            + "。\n请先退出游戏/模拟器，再写入存档。"
        )

    final_slots = [validate_slot(item.slot or "") for item in items]
    if len(set(final_slots)) != len(final_slots):
        raise ConvertError("源存档中有重复的槽位。")

    log(f"目标：{target.data_root}")
    log(describe_target(target))
    log(f"使用 {target.template_slot} 的 ASAV v2 头部作为格式模板。")

    try:
        target_info_jsav, _, target_report = codec.decrypt_save(target.template_raw, log=_noop)
        if target_report.get("ok"):
            info, _ = codec.parse_jsav(target_info_jsav)
            target_counts = (int(info.get("code", 0)), int(info.get("script", 0)))
        else:
            target_counts = None
    except Exception:
        target_counts = None

    planned: list[tuple[SourceItem, str, str, int, bytes, dict[str, bytes]]] = []
    for item, slot in zip(items, final_slots):
        title = _clean_title(item.title, slot)
        timestamp = int(item.timestamp if item.timestamp is not None else time.time())
        if target_counts is not None and item.section_counts and target_counts != item.section_counts:
            warning = (
                f"{slot} 的 section 数为 {item.section_counts}，目标模板为 {target_counts}；"
                "游戏版本可能不同，写入后未必能读取。"
            )
            messages.append(warning)
            log("警告：" + warning)
        log(f"正在转换 {slot}（{slot_label(slot)}，标题：{title}）…")
        patched = _patch_template(codec, target.template_raw, slot, title, timestamp)
        try:
            raw, ok = codec.encrypt_save(item.jsav, patched, log=_noop)
        except Exception as exc:  # noqa: BLE001
            raise ConvertError(f"{slot} 重新加密失败：{exc}") from exc
        if not ok:
            raise ConvertError(f"{slot} 转换后自检失败。")
        files = _slot_files(codec, raw)
        try:
            jsav2, _, rep = codec.decrypt_save(raw, log=_noop)
        except Exception as exc:  # noqa: BLE001
            raise ConvertError(f"{slot} 写入前校验失败：{exc}") from exc
        if not rep.get("ok") or jsav2 != item.jsav:
            raise ConvertError(f"{slot} 的转换后 JSAV 与原 JSAV 不一致。")
        planned.append((item, slot, title, timestamp, raw, files))

    backup: Path | None = None
    # All conversions and self-checks are done before touching the target.
    if make_backup:
        log("正在备份目标 saves 目录…")
        backup = backup_saves(target.data_root)
        log(f"备份已保存：{backup}")

    created: list[Path] = []
    installed: list[InstalledSave] = []
    try:
        for item, slot, title, timestamp, raw, files in planned:
            slot_dir = _find_or_create_slot_dir(target.scid, slot)
            version = _next_version(slot_dir)
            version_name = f"v{version}"
            dest_dir = slot_dir / version_name
            if dest_dir.exists():
                raise ConvertError(f"目标版本目录已经存在：{dest_dir}")
            # Stage in the target's own directory; rename at the end is atomic on NTFS.
            tmp_dir = slot_dir / f".{version_name}.new-{os.getpid()}"
            if tmp_dir.exists():
                shutil.rmtree(tmp_dir)
            tmp_dir.mkdir()
            try:
                for name, data in files.items():
                    (tmp_dir / name).write_bytes(data)
                tmp_dir.rename(dest_dir)
            except Exception:
                shutil.rmtree(tmp_dir, ignore_errors=True)
                raise
            created.append(dest_dir)
            # Read it back like the game's save code does.
            check_raw = (dest_dir / "0").read_bytes()
            check_header = codec.parse_header(check_raw)
            expected = _slot_files(codec, check_raw)
            if (
                check_header.get("slot") != slot
                or check_header.get("title") != title
                or any((dest_dir / name).read_bytes() != expected[name] for name in ("1", "manifest"))
            ):
                raise ConvertError(f"{slot} 写入后槽位文件校验失败。")
            installed.append(
                InstalledSave(
                    slot=slot,
                    version=version_name,
                    folder=dest_dir,
                    title=title,
                    timestamp=timestamp,
                    source_format=item.source_format,
                )
            )
            messages.append(f"已写入 {slot} / {version_name}（{title}）")
            log(f"已写入：{slot} / {version_name}（{title}）")
    except Exception:
        for dest in created:
            try:
                shutil.rmtree(dest, ignore_errors=True)
            except Exception:
                pass
        raise

    log("完成。已保留目标原有的 Player、设置和其他存档槽。")
    return ConversionResult(target=target, backup=backup, installed=installed, messages=messages)


def target_slot_summaries(target: TargetInfo) -> list[tuple[str, str, str]]:
    out: list[tuple[str, str, str]] = []
    for slot in target.slots:
        name = str(slot.header.get("slot", slot.name))
        title = str(slot.header.get("title", "") or slot.name)
        out.append((name, title, slot.version))
    return out
