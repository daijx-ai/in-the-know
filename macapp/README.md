# 心里有数 · 菜单栏应用

常驻菜单栏的原生 Swift 应用：图标旁的数字 = 要你动手 + 等你一句话；点开是按“谁来动”分组的今日简报。

## 构建

```sh
./macapp/scripts/build.sh        # 产出 macapp/build/心里有数.app（ad-hoc 签名并校验）
```

不需要 Xcode 工程，一条 `swiftc` 编 `Sources/*.swift`。

## 对着桩服务跑

```sh
cd macapp
python3 dev/stub_server.py &                       # 默认 47827；--scenario empty|sparse|stale|error500，--due-in 20
XLYS_BASE_URL=http://127.0.0.1:47827 XLYS_DATA_DIR=/tmp/xlys-test \
  ./build/心里有数.app/Contents/MacOS/Xinliyoushu
```

- `XLYS_BASE_URL`：改服务基址；设了就不托管服务。
- `XLYS_DATA_DIR`：数据目录（默认 `~/Library/Application Support/心里有数`）。本应用只写其中的 `macapp-state.json`。
- `XLYS_PROJECT_DIR` / `XLYS_PORT`：临时覆盖设置里的项目目录和端口（测服务托管、外盘没插时用）。

## 出快照（不显示窗口）

```sh
XLYS_BASE_URL=http://127.0.0.1:47827 ./build/心里有数.app/Contents/MacOS/Xinliyoushu --snapshot /tmp/x/brief.png [--fixture dev/fixture-brief.json] [--expanded]
```

生成 `brief-light.png`、`brief-dark.png`；`--expanded` 会展开三个收起的组，并按完整高度出图；`--pick-date <id>` 展开那一条的“改期 › 选日期…”。

## 调试入口（和按钮走同一条代码路径）

`--act <id|-> <act>`（改期加 `--when tonight|tomorrow|weekend|nextmon` 或 `--date YYYY-MM-DD`）、`--dispatch <id> [--note 一句]`、`--ask 一句`、`--undo`、`--refresh`、`--open full|time|settings`、`--show`、`--quit-after 秒`；
`--selftest` 跑解码和通知规则的单元级检查。

`dev/fixture-brief.json` 和 `dev/samples/` 全部是编造的数据。
