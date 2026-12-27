# virtuoso-harness

`vh` 是 Virtuoso Harness 的命令行客户端。在终端运行 `vh` 命令时，客户端会把请求发给本机或通过 SSH 连接的项目守护进程。守护进程在目标机上操作 Virtuoso 设计、运行 Spectre 或 OCEAN 仿真、查询 PSF 结果，默认以 JSON 返回。查看 [七组命令与操作约定](SKILL.md) 或运行 `vh --help`。

给 Agent 部署 Skill 时，把 `SKILL.md` 和整个 [references/](references/) 一起复制到同一技能目录，例如 `.agents/skills/virtuoso-harness/`。默认只加载主文件，按任务读取对应参考。

## 安装与连接

使用 Python 3.11+ 和 uv，在项目根目录安装。SSH 模式在两端安装同一版本。

```sh
uv venv .venv
source .venv/bin/activate
uv pip install -e '.[snap]'
```

仓库的 [site-packages/](site-packages/) 内含 [virtuoso-bridge-lite 1.1.3](https://github.com/Arcadia-1/virtuoso-bridge-lite/tree/4867390a63fcdb3be2abbddf5ed85e79004a3d47) 的完整 Python 运行包和 [MIT 许可证](site-packages/LICENSE)。uv 从这里安装 Bridge，无需额外克隆。使用标准 pip 时请显式指定本地包，运行 `python -m pip install ./site-packages -e '.[snap]'`。其余 Python 依赖仍需从软件源或缓存获取。

在目标机配置好项目的 `cds.lib`、Cadence 环境和许可，进入设计目录启动服务。

```sh
cd /path/to/design
vh daemon start --work-dir "$PWD"
vh daemon status
vh inspect libs
```

本机启动会自动选中该项目。跨机器时，在客户端运行 `vh connect HOST --work-dir /path/to/design`，使用 SSH 配置中的主机别名和服务端实际绝对路径。通过 `--profile NAME` 切换会话。默认输出单行 JSON，加 `--human` 查看摘要。完成后用 `vh daemon stop` 关闭所选服务。

## 查询与切图

```sh
vh inspect cell LIB CELL layout --geo
vh snap layout LIB CELL layout --roi=-1,0,20,12 --layers 11/0,12/0 --drc=4,5,6,7
vh sim run rc.scs
vh sim status ID
vh sim list ID
vh sim list ID --analysis dcOp.dc --match 'M1:*' --limit 12
vh sim query ID 'min(out),max(out)'
vh snap wave ID in,out --window 0,100ns
```

将 `LIB CELL` 换成实际库与单元，`ID` 换成返回的 `data.run_id`。仿真默认异步提交，兼容旧的 `--detach` 参数。输入为已有的服务端网表或 OCEAN 脚本，需自行确保输入反映最新设计。等任务成功后再查询。PNG 写入客户端当前目录的 `.vh_cache/`。

若 `data.state` 为 `failed`，先看 `data.diagnostic` 中的首条引擎报错，再按需查看服务端 `data.log`。成功后可用 `sim list` 分页查找文件或字段，默认返回 20 个名称及元数据。已知名称可直接查询。

用 `vh sim eval` 在服务端作业目录内运行完整 Python。单个表达式的值直接返回到 `data`。`--file` 读取客户端的 UTF-8 文件，脚本通过 `result` 返回最多 64 KiB 的 JSON 摘要。子进程具备守护进程账户的权限，只执行可信代码。复数增益、相位、0 dB 交越和 OP 组合计算见 [PSF 测量示例](references/psf.md#python-in-the-job-directory)。

```sh
vh sim eval ID 'op("dcOp.dc")["M1"]["gm"]'
vh sim eval ID --file ac.py --timeout 30
```

- 服务端按需从 PATH 查找工具，可在启动前设置 `VH_VIRTUOSO`、`VH_SPECTRE`、`VH_OCEAN`、`VH_PSF`、`VH_STRMOUT`。独立 Spectre 不启动 Virtuoso。读取二进制 PSF 需要 Cadence `psf`，画波形需要服务端 Pillow。
- 版图通过 OA 定位已保存视图，由 `strmout` 导出。`--layer-map FILE` 指定服务端 Cadence 层表，`--lyp FILE` 提供 KLayout 名称和配色。默认可设 `VH_LAYER_MAP`、`VH_LYP`。负坐标用 `--roi=-1,...`，多个标注重复 `--drc`。
- `--render-side auto` 优先在服务端用 `klayout.db` 和 Pillow 渲染。依赖缺失时回退到客户端，临时传输压缩 GDS，出图后清理。仅允许回传 PNG 时用 `remote`，强制客户端渲染用 `local`。老系统可在服务端安装基础包 `uv pip install -e .`，按需另装 `Pillow>=10.1`。

## 录样与验收

在可信的示例项目运行 `vh daemon start --record DIR`，再执行 OA 操作。服务端 `DIR/skill.jsonl` 追加真实桥接输入与输出，`meta.recorded` 表示本次调用是否录样。令牌会遮盖，设计信息仍可能保留。录样、PDK、网表、PSF 和 GDS 留在受控目录。
