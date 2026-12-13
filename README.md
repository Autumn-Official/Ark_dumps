# Ark-dumper

Arknights（明日方舟）IL2CPP 转储工具集。支持两条链路：

- **Android**：Frida 注入进程，从内存中提取 `libil2cpp.so` 与 `global-metadata.dat`
- **PC**：直接读取官方 Windows 客户端的 `GameAssembly.dll` 与 `global-metadata.dat`，离线运行、不注入、不触碰 ACE

两条链路最终都产出 `dump.cs`、`DummyDll/*.dll`、`il2cpp.h`、`script.json`、`stringliteral.json`，供 dnSpy / ILSpy / IDA / Ghidra 做静态分析。

## 特性

- 自动寻址：无需手输 CodeRegistration / MetadataRegistration，dumper 自动搜索并校验
- metadata 归一化：自动识别并修正国服 PC 客户端的非标准记录宽度，恢复自动搜索路径
- DummyDll 修复：修复官方 Il2CppDumper 在非标 assemblies 表上崩溃的问题
- 多区域支持：Android 端按包名区分 Global / CN / TW / B 服等客户端，产物互不覆盖
- 版本无关：不绑定具体客户端版本，游戏更新后无需改动（除非官方再次修改 metadata 结构）

## 目录结构

```
Ark-dumper/
├── PC_dump-V1.0.py          # PC 版入口（离线、单次完整转储）
├── Android_dump-V2.0.py     # Android 版入口（推荐版本）
├── Android_dump-V1.0.py     # Android 版历史实现
├── agent.js                 # Frida agent，负责内存扫描与导出
├── requirements.txt         # Python 依赖
├── Il2CppDumper-ark/        # 修复版 Il2CppDumper（PC 转储必须使用）
├── Il2CppDumper/            # 官方 Il2CppDumper v6.7.46（自包含单文件）
├── Il2CppDumper-src/        # 修复版完整源码
├── dumps/                   # Android 原始转储产物（gitignored）
├── DummyDlls/               # 最终产物（gitignored）
├── data/                    # 历史版本产物归档（gitignored）
├── tools/                   # dnSpy / x64dbg / Scylla 等本地工具（gitignored）
└── platform-tools/          # adb（gitignored）
```

## 环境要求

**PC 端**

- Windows 10/11
- Python 3.10+
- **.NET 8 Desktop Runtime**（`Il2CppDumper-ark/` 是框架依赖版，缺失会报 `You must install .NET Desktop Runtime`）

**Android 端（PC 侧）**

- Python 3.10+，安装 `pip install -r requirements.txt`（`frida==17.7.3`、`dnfile`、`websockets` 等）
- USB 驱动 + 开启 USB 调试
- 可选：`platform-tools/adb.exe`（找不到时回退系统 PATH）

**Android 端（设备侧）**

- Root 权限
- Termux 或其他终端，运行 `frida-server`（版本需与 PC 端 frida 匹配）
- 目标 Arknights 客户端保持前台显示

## 快速开始

### PC 客户端

```bat
python PC_dump-V1.0.py --game "E:\Hypergryph Launcher\games\Arknights Game"
```

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--game` | 无，必须提供 | 游戏安装根目录（其下含 `GameAssembly.dll`） |
| `--out` | `DummyDlls/<游戏目录名>` | 产物最终目录，已存在会被覆盖 |
| `--work` | 仓库内临时目录 | 中间工作区，成功后自动清理 |
| `--dumper` | `Il2CppDumper-ark/` | 指定 dumper 目录，一般不需要改 |
| `--no-full` | 关闭 | 只生成 `dump.cs`，跳过结构体与 DummyDll，速度快很多 |

产物默认位于 `DummyDlls/<游戏目录名>/`：

```
dump.cs              类、字段、方法签名
stringliteral.json   字符串字面量
il2cpp.h             C++ 结构体头（full）
script.json          IDAPython 数据（full）
DummyDll/*.dll       桩程序集，dnSpy 可直接打开（full）
```

### Android 客户端

1. 设备执行 `su`，启动 `frida-server`（默认端口 `27042`；若用 `-l 0.0.0.0:<port>` 自定义，需同步修改 `Android_dump-V2.0.py` 中 `FRIDA_PORT`）
2. 打开 Arknights 客户端并停留在前台
3. 连接 USB，PC 上执行：

```bat
python Android_dump-V2.0.py
```

脚本会自动完成：连接前台进程 → 注入 `agent.js` → 扫描并导出内存块 → 必要时通过 ADB 兜底恢复 metadata → 调用 Il2CppDumper。

产物：

```
dumps/<包名>/          原始 libil2cpp.so、global-metadata.dat
DummyDlls/<包名>/      最终 dump 产物
```

### Android 客户端（模拟器方案）

真机不便 root 或没有真机时，可以在模拟器里完成同样的流程：

1. 准备已植入 Frida 的修改版客户端（APK 内置 frida gadget），无需再向游戏进程做额外注入
2. 自行使用合适的启动器启动修改版客户端，待其停留在前台
3. PC 通过 ADB 连接模拟器（如 MuMu `127.0.0.1:7555`、雷电 `127.0.0.1:5555`），模拟器需开启 ADB 调试
4. 端口不是默认 `27042` 时，同步修改 `Android_dump-V2.0.py` 中的 `FRIDA_PORT`，然后执行：

```bat
python Android_dump-V2.0.py
```

注意事项：

- 模拟器一般为 x86/x86_64，客户端只提供 arm 库时需要模拟器自带指令翻译；dump 出的 `libil2cpp.so` 架构随之变化，Il2CppDumper 对 x86_64 / arm64 均支持
- 修改版客户端已内嵌 gadget，`agent.js` 的反检测层可保持默认开启

## 两个 Il2CppDumper 的区别

| 目录 | 来源 | 适用场景 |
|---|---|---|
| `Il2CppDumper-ark/` | 基于 v6.7.46 重新编译并打补丁（.NET 8） | **国服 PC 客户端必须使用**，否则 DummyDll 生成失败 |
| `Il2CppDumper/` | 官方 v6.7.46 自包含单文件 | 通用，可用于其他普通 Unity 游戏 |
| `Il2CppDumper-x86.exe` | 官方 32 位构建 | 处理 32 位原生二进制时使用 |

`Il2CppDumper-ark/` 的两处改动：

1. **DummyDll 程序集名兜底**：国服客户端的 `image.assemblyIndex` 使用 token 编码（`0x02000001`）且 assemblies 表布局非标，官方代码会取到空名并抛 `ArgumentNullOrEmptyException`。修复版在取不到有效程序集名时改用 image 名。
2. **配置不再被强制覆盖**：`GenerateDummyDll` 由 `config.json` 决定。

这两处改动不影响标准 metadata 的游戏；完整源码见 `Il2CppDumper-src/`。

## 为什么需要归一化 metadata

国服 PC 客户端（v29）有两张表的记录比 Il2CppDumper 预期的更宽：

| 表 | 客户端实际 | v29 标准 |
|---|---|---|
| `Il2CppTypeDefinition` | 92 字节 | 88 字节 |
| `Il2CppImageDefinition` | 64 字节 | 40 字节 |

Il2CppDumper 依据 header 的 size 字段反推记录数，image 表的尾部填充会让它误判为 **190 个 image**（实际 95 个）。这会导致：

1. CodeRegistration 的 `codeGenModulesCount` 校验失败
2. 回退到 exec 段搜索并置 `pointerInExec = true`
3. MetadataRegistration 校验使用错误的地址范围，返回 0
4. 最终报错：`ERROR: Can't use auto mode to process file, try manual mode.`

归一化脚本会在运行前检测并压平这两张表（92→88、64→40），修正 header 偏移，之后整条自动路径恢复正常。

成功的自动搜索输出类似：

```
[probe] methodCount=329662 typeCount=52271 imageCount=95 ImageBase=180000000
[probe] CR=187430950 MR=188008920 pointerInExec=False dataSecs=5
CodeRegistration : 187430950
MetadataRegistration : 188008920
```

`pointerInExec=False` 表示走的是正常数据段路径，而非回退路径。

## 常见问题

**`MetadataRegistration : 0`**

metadata 未归一化，或归一化未生效。确认使用 `PC_dump-V1.0.py` 的完整流程，不要绕过脚本直接调用 exe 并传入原始 `global-metadata.dat`。

**`Unexpected UTF-8 BOM (decode using utf-8-sig)`**

`Il2CppDumper-ark/config.json` 被以带 BOM 的 UTF-8 保存。用无 BOM 的 UTF-8 重写该文件。

**`InvalidOperationException` 出现在 dump 结束后**

`config.json` 中 `RequireAnyKey` 为 `true`，在 stdin 被重定向时会崩溃。脚本会自动改写为 `false`。

**`You must install .NET Desktop Runtime`**

安装 [.NET 8 Desktop Runtime](https://dotnet.microsoft.com/download/dotnet/8.0)。

**`ERROR: This file may not be a il2cpp file`**

`GameAssembly.dll` 被壳保护或版本不匹配。确认 dll 与 metadata 来自同一客户端版本，且未被安全软件修改。

**dnSpy 打开 DummyDll 报缺少引用**

把 `DummyDll/` 整个目录设为程序集搜索路径，目录内包含 `Il2CppDummyDll.dll`。

## 版本适配

- 只更新内容、metadata 布局不变：全自动，无需改动
- typeDefinition 宽度再次变化：脚本会明确报 `Unsupported v29 metadata type-definition layout`
- metadata 版本升至 v30+：需同步升级 Il2CppDumper 与归一化逻辑
- 调整 `Il2CppDumper-src/` 后重新编译：

```bat
cd Il2CppDumper-src
dotnet build -c Release
```

把 `Il2CppDumper/bin/Release/net8.0/` 下的产物复制到 `Il2CppDumper-ark/` 即可。

## 致谢

- [elbriant/sagapi-dumper](https://github.com/elbriant/sagapi-dumper) — Android 转储脚本的原始基础
- [Tim23333/Arknights_timer](https://github.com/Tim23333/Arknights_timer) — PC 转储脚本的原始基础
- [Perfare/Il2CppDumper](https://github.com/Perfare/Il2CppDumper) — IL2CPP 转储核心
- [frida/frida](https://github.com/frida/frida) — Android 运行时注入

## 免责声明

- 本项目大量使用 TRAE , DeepSeek 等AI工具，用于辅助逆向分析与调试以及生成代码。
- 本项目仅用于学习、研究与互操作性分析。请遵守游戏服务条款与当地法律法规，不要将产物用于作弊、外挂或其他破坏游戏公平性的用途。
