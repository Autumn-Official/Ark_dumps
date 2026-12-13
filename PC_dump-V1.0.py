#!/usr/bin/env python3
"""PC_dump-V1.0.py — 用 Il2CppDumper-ark 对 Arknights PC 客户端执行一次完整 IL2CPP 转储。

用法：
    python PC_dump-V1.0.py --game "E:\\Hypergryph Launcher\\games\\Arknights"

产物（原 run-<uuid>/pc_dump 的内容）默认落到 DummyDlls/<游戏目录名>/，成功后
临时工作目录会自动清理：
    dump.cs            类、字段、方法签名
    stringliteral.json 字符串字面量
    il2cpp.h           C++ 头（full 模式）
    script.json        IDAPython 数据（full 模式）
    DummyDll/*.dll     桩程序集（full 模式）

示例：游戏路径为 E:\\Hypergryph Launcher\\games\\Arknights 时，产物落到
      <repo>/DummyDlls/Arknights/（与 --out 指定的最终目录语义一致）。

--out 可把产物移到指定目录（会覆盖）。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import struct
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from uuid import uuid4


# ============================================================================
# 内联自 il2cpp_metadata.py —— 归一化 Arknights PC 的 v29 扩展 metadata
#
# PC 客户端的两个记录表比 Il2CppDumper v6.7.46 预期的要宽：
#   Il2CppTypeDefinition : 92 bytes -> 88 bytes （+64 处多了 4 字节字段）
#   Il2CppImageDefinition: 64 bytes -> 40 bytes （每条多了 24 字节的零尾）
# Il2CppDumper 从 header 的 size 字段反推记录数，image 表的 padding 让它
# 误判为 190 个 image（实际 95 个），导致 CodeRegistration 搜索失败并回退
# 到 exec-section 模式，最终 MetadataRegistration 返回 0 条 type pointer。
# 归一张表就恢复整条自动路径。
# ============================================================================
HEADER_FIELDS = 68
TYPE_DEFS_OFFSET_INDEX = 40
TYPE_DEFS_SIZE_INDEX = 41
IMAGES_OFFSET_INDEX = 44
IMAGES_SIZE_INDEX = 45
STRING_SIZE_INDEX = 7

TYPE_DEF_RECORD_EXT = 92
TYPE_DEF_RECORD_STD = 88
TYPE_DEF_TOKEN_OFFSET = 88
TYPE_DEF_EXTRA_OFFSET = 64

IMAGE_RECORD_EXT = 64
IMAGE_RECORD_STD = 40
IMAGE_TAIL = IMAGE_RECORD_EXT - IMAGE_RECORD_STD


def _shrink_table(data: bytearray, header: list, offset_index: int, size_index: int,
                  old: int, new: int, drop_from: int) -> tuple[bytearray, int]:
    """Remove (old - new) bytes at drop_from from every record of one table."""
    start = header[offset_index]
    size = header[size_index]
    count = size // old
    drop_to = drop_from + (old - new)
    records = b"".join(
        data[start + i * old: start + i * old + drop_from]
        + data[start + i * old + drop_to: start + (i + 1) * old]
        for i in range(count)
    )
    delta = size - len(records)
    out = bytearray(data[:start] + records + data[start + size:])
    for index in range(2, len(header), 2):
        if header[index] >= start + size:
            header[index] -= delta
    header[size_index] = len(records)
    return out, count


def _looks_like_extended_images(data: bytearray, header: list) -> bool:
    """True when the image table is 64-byte records (standard 40 + 24 tail bytes)."""
    start = header[IMAGES_OFFSET_INDEX]
    size = header[IMAGES_SIZE_INDEX]
    if size == 0 or size % IMAGE_RECORD_EXT:
        return False
    count = size // IMAGE_RECORD_EXT
    string_size = header[STRING_SIZE_INDEX]
    previous = -1
    for index in range(count):
        base = start + index * IMAGE_RECORD_EXT
        name_index = struct.unpack_from("<I", data, base)[0]
        if name_index >= string_size or name_index <= previous:
            return False
        previous = name_index
    return True


def normalize_metadata(source: Path, output: Path) -> dict:
    """Normalize the Arknights v29 extended metadata layout to standard v29.

    Returns {normalized, path, ...changes} dict. Only the cache copy (output)
    is rewritten; the original binary is never touched."""
    data = bytearray(source.read_bytes())
    if len(data) < 272:
        raise ValueError("Truncated IL2CPP metadata header")
    header = list(struct.unpack_from("<%dI" % HEADER_FIELDS, data))
    if header[:2] != [0xFAB11BAF, 29]:
        return {"normalized": False, "path": str(source), "reason": "non-v29 metadata"}

    changes: dict = {}

    # --- Il2CppTypeDefinition: 92 -> 88 ---
    start = header[TYPE_DEFS_OFFSET_INDEX]
    size = header[TYPE_DEFS_SIZE_INDEX]
    if start + size > len(data):
        raise ValueError("Invalid metadata type-definition range")
    if size % TYPE_DEF_RECORD_EXT == 0:
        count = size // TYPE_DEF_RECORD_EXT
        for index in range(count):
            base = start + index * TYPE_DEF_RECORD_EXT
            token = struct.unpack_from("<I", data, base + TYPE_DEF_TOKEN_OFFSET)[0]
            name, namespace = struct.unpack_from("<2I", data, base)
            if token != 0x02000000 + index + 1 and token >> 24 != 2:
                raise ValueError(f"Invalid extended type token at {index}")
            if name >= header[STRING_SIZE_INDEX] or namespace >= header[STRING_SIZE_INDEX]:
                raise ValueError(f"Invalid extended type name at {index}")
        data, count = _shrink_table(
            data, header, TYPE_DEFS_OFFSET_INDEX, TYPE_DEFS_SIZE_INDEX,
            TYPE_DEF_RECORD_EXT, TYPE_DEF_RECORD_STD, TYPE_DEF_EXTRA_OFFSET,
        )
        changes["type_definitions"] = {
            "source_record_size": TYPE_DEF_RECORD_EXT,
            "record_size": TYPE_DEF_RECORD_STD,
            "count": count,
            "removed_field_offset": TYPE_DEF_EXTRA_OFFSET,
        }
    elif size % TYPE_DEF_RECORD_STD:
        raise ValueError("Unsupported v29 metadata type-definition layout")

    # --- Il2CppImageDefinition: 64 -> 40 ---
    if _looks_like_extended_images(data, header):
        data, count = _shrink_table(
            data, header, IMAGES_OFFSET_INDEX, IMAGES_SIZE_INDEX,
            IMAGE_RECORD_EXT, IMAGE_RECORD_STD, IMAGE_RECORD_STD,
        )
        changes["images"] = {
            "source_record_size": IMAGE_RECORD_EXT,
            "record_size": IMAGE_RECORD_STD,
            "count": count,
            "removed_tail": IMAGE_TAIL,
        }

    if not changes:
        return {"normalized": False, "path": str(source), "reason": "already standard"}

    struct.pack_into("<%dI" % HEADER_FIELDS, data, 0, *header)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(data)
    return {"normalized": True, "path": str(output), **changes}


# Il2CppDumper 6.7.x 默认 config；用户自带 config.json 时只强制改写三个关键项。
DEFAULT_CONFIG: dict = {
    "DumpMethod": True,
    "DumpField": True,
    "DumpProperty": True,
    "DumpAttribute": True,
    "DumpEnum": True,
    "DumpTypeDefIndex": False,
    "GenerateAssembly": False,
    "GenerateStruct": True,
    "GenerateDummyDll": True,
    "GenerateScript": True,
    "RequireAnyKey": True,
    "ForceIl2CppVersion": False,
    "ForceVersion": 24,
    "ForceDump": False,
    "NoRedirectedPointer": False,
    "DumpMethodOffset": True,
}

REQUIRED_FULL = ("dump.cs", "stringliteral.json", "il2cpp.h", "script.json", "DummyDll")
REQUIRED_LITE = ("dump.cs", "stringliteral.json")


def sha256_file(path: Path) -> str:
    h = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run(command, log: Path, *, cwd: Path, env=None) -> None:
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("w", encoding="utf-8") as stream:
        result = subprocess.run(
            [str(item) for item in command],
            cwd=str(cwd),
            stdout=stream,
            stderr=subprocess.STDOUT,
            env=env,
            creationflags=0x08000000 if os.name == "nt" else 0,
        )
    if result.returncode:
        tail = log.read_text(encoding="utf-8", errors="replace").splitlines()[-12:]
        raise RuntimeError(
            f"Command failed ({result.returncode}): {log.name}\n" + "\n".join(tail)
        )


def dump_pc(game: Path, work: Path, dumper_dir: Path, *, full: bool = True) -> tuple[Path, dict]:
    if not (game / "GameAssembly.dll").is_file():
        raise FileNotFoundError(f"GameAssembly.dll 不存在: {game}")
    if not (dumper_dir / "Il2CppDumper.exe").is_file():
        raise FileNotFoundError(f"Il2CppDumper.exe 不存在: {dumper_dir}")

    tool_dir = work / "toolchain"
    if tool_dir.exists():
        shutil.rmtree(tool_dir)
    shutil.copytree(dumper_dir, tool_dir)
    tool = tool_dir / "Il2CppDumper.exe"

    config_path = tool_dir / "config.json"
    if config_path.is_file():
        config = json.loads(config_path.read_text(encoding="utf-8"))
    else:
        config = dict(DEFAULT_CONFIG)
    config.update(
        RequireAnyKey=False,
        GenerateStruct=full,
        ForceIl2CppVersion=False,
    )
    write_json(config_path, config)

    source = game / "Arknights_Data/il2cpp_data/Metadata/global-metadata.dat"
    if not source.is_file():
        raise FileNotFoundError(f"global-metadata.dat 不存在: {source}")
    metadata = normalize_metadata(source, work / "metadata_standard.dat")

    output = work / "pc_dump"
    if output.exists():
        shutil.rmtree(output)
    output.mkdir()

    log = work / "il2cpp.log"
    env = os.environ.copy()
    env["PATH"] = str(game) + os.pathsep + env.get("PATH", "")
    # cwd 设为 toolchain：无论 dumper 从 cwd 还是 exe 目录读 config.json，都能读到。
    run([tool, game / "GameAssembly.dll", metadata["path"], output], log, cwd=tool_dir, env=env)

    text = log.read_text(encoding="utf-8", errors="replace")
    if "Done!" not in text or "Some errors in dumping" in text or "An error occurred" in text:
        raise RuntimeError(f"IL2CPP 转储未完整完成，见 {log}")

    required = REQUIRED_FULL if full else REQUIRED_LITE
    missing = [name for name in required if not (output / name).exists()]
    if missing:
        raise RuntimeError(f"缺少产物 {missing}，见 {log}")

    return output / "dump.cs", metadata


def summarize(pc_dump: Path) -> dict:
    info: dict = {}
    for path in sorted(pc_dump.iterdir()):
        if path.is_file():
            info[path.name] = {"sha256": sha256_file(path), "size": path.stat().st_size}
    dummy = pc_dump / "DummyDll"
    if dummy.is_dir():
        info["DummyDll/"] = {"count": sum(1 for _ in dummy.iterdir())}
    dump = pc_dump / "dump.cs"
    if dump.is_file():
        text = dump.read_text(encoding="utf-8", errors="replace")
        info["_stats"] = {
            "classes": text.count("\npublic class ") + text.count("\ninternal class "),
            "enums": text.count("\npublic enum ") + text.count("\ninternal enum "),
            "lines": text.count("\n") + 1,
        }
    return info


def _ask_game_dir() -> Path | None:
    """弹目录选择框，返回所选游戏目录；取消时返回 None。"""
    try:
        import tkinter as tk
        from tkinter import filedialog
    except Exception as exc:
        print(f"[-] 无法导入 tkinter（{exc}），请改用 --game 传路径。", file=sys.stderr)
        return None
    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
    except Exception:
        pass
    try:
        chosen = filedialog.askdirectory(
            title="选择 Arknights 安装目录（包含 GameAssembly.dll）",
            mustexist=True,
        )
    finally:
        root.destroy()
    if not chosen:
        return None
    return Path(chosen)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Arknights PC IL2CPP 完整转储",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--game", type=Path, default=None,
                        help="Arknights 安装目录；省略时弹目录选择框")
    parser.add_argument("--dumper", type=Path, default=None,
                        help="Il2CppDumper 目录（含 .exe），默认 <repo>/Il2CppDumper-ark")
    parser.add_argument("--work", type=Path, default=None,
                        help="工作区根，默认 <repo>/.cache/pc_dump（成功后自动清理）")
    parser.add_argument("--out", type=Path, default=None,
                        help="产物最终目录（会覆盖），默认 <repo>/DummyDlls/<游戏目录名>")
    parser.add_argument("--full", action="store_true", default=True,
                        help="生成 il2cpp.h / script.json / DummyDll（默认）")
    parser.add_argument("--no-full", dest="full", action="store_false",
                        help="只生成 dump.cs 和 stringliteral.json")
    args = parser.parse_args(argv)

    if args.game is None:
        print("[game  ] 未指定 --game，弹出目录选择框...")
        picked = _ask_game_dir()
        if picked is None:
            print("[-] 未选择游戏目录，已取消。", file=sys.stderr)
            return 1
        args.game = picked

    repo = Path(__file__).resolve().parent
    game = args.game.expanduser().resolve()
    dumper = (args.dumper or (repo / "Il2CppDumper-ark")).expanduser().resolve()
    work_root = (args.work or (repo / ".cache" / "pc_dump")).expanduser().resolve()

    run_dir = work_root / f"run-{uuid4().hex[:8]}"
    run_dir.mkdir(parents=True, exist_ok=True)

    print(f"[repo  ] {repo}")
    print(f"[game  ] {game}")
    print(f"[dumper] {dumper}")
    print(f"[work  ] {run_dir}")
    print(f"[mode  ] {'full' if args.full else 'lite'}")

    try:
        dump_path, metadata = dump_pc(game, run_dir, dumper, full=args.full)
    except Exception as exc:
        print(f"[fail ] {exc}", file=sys.stderr)
        log = run_dir / "il2cpp.log"
        if log.is_file():
            print(f"[log  ] {log}", file=sys.stderr)
            for line in log.read_text(encoding="utf-8", errors="replace").splitlines()[-30:]:
                print(f"    {line}", file=sys.stderr)
        return 1

    pc_dump_dir = dump_path.parent
    out = (args.out.expanduser().resolve()
           if args.out is not None
           else repo / "DummyDlls" / game.name)

    if out.exists():
        shutil.rmtree(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(pc_dump_dir), str(out))
    pc_dump_dir = out
    dump_path = out / "dump.cs"

    print(f"[ok   ] dump.cs: {dump_path}")
    print(f"[ok   ] metadata: {metadata}")
    print("[info ] 产物:")
    for name, info in summarize(pc_dump_dir).items():
        if name == "_stats":
            print(f"        统计: {info}")
        else:
            print(f"        {name}: {info}")

    if run_dir == out or run_dir in out.parents:
        print(f"[info ] --out 位于临时目录内，跳过清理: {run_dir}")
    else:
        try:
            shutil.rmtree(str(run_dir))
            print(f"[info ] 临时目录已清理: {run_dir}")
        except OSError as exc:
            print(f"[!    ] 临时目录清理失败（可手动删）: {run_dir} -> {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())