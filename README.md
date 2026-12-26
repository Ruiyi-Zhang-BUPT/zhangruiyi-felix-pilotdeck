# zhangruiyi-felix-pilotdeck

ACPs 重构版（ACPs-R）v0.1 的本地旁路适配项目（pilotdeck）。

- 立项书：`docs/project-charter.md`
- 设计自答：`docs/grilling-decisions.md`
- spec：`.scratch/acps-integration/spec.md`
- tickets：`.scratch/acps-integration/issues/`
- 共享核心：`../acps-refactored`；程序总纲：`../docs/program-charter.md`
- 运行/证据：见后（ticket 03 填写）

快速验证（实现完成后）：

```bash
.venv/bin/python -m pytest -q
.venv/bin/python -m pilotdeck_acps.cli demo --out evidence/demo
```
