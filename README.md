# 心里有数 · In the Know

一个常驻 Mac 菜单栏的个人值班台：把挂在脑子里的事收进一本总账，告诉你「到什么时候之前，哪几件要你动手，其他都不用想」。

它和日程应用 **[朝夕（Dawn to Dusk）](https://github.com/daijx-ai/dawn-to-dusk)** 是一对：

- **朝夕**管「什么时候做」和所有提醒；
- **心里有数**管「有什么事、做没做」：它读朝夕的日程和清单，前几天过了点还没勾掉的事会收进来问你；你在菜单栏里点「完成」，朝夕里那条会一起勾上（可以撤销）。

## 一键安装（朝夕 + 心里有数，装好就是联动的）

打开「终端」，粘贴这一行回车：

```sh
curl -fsSL https://github.com/daijx-ai/in-the-know/releases/latest/download/install.sh | bash
```

它会：

1. 检查系统（macOS 15 或更新，Apple 芯片和 Intel 都可以）；
2. 如果这台 Mac 还没有苹果的「命令行开发者工具」（心里有数要用里面自带的 python3），弹出安装窗口——点「安装」，装完再运行一次上面那行；
3. 从 GitHub Release 下载两个应用，装到 `~/Applications`（旧版本会先放进废纸篓），打开它们，并把心里有数设成登录时启动；
4. 如果检测到 [Claude Code](https://claude.com/claude-code)，问你要不要打开每天的 AI 扫描（可以先不开）。

装完第一次打开，macOS 会问能不能发通知，点允许。朝夕想开机自动打开：朝夕「设置 → 其他」里打开「登录后打开朝夕」。

> 应用没有经过苹果公证。用上面的命令安装不会被拦；如果你是从网页手动下载 zip 再双击打开，macOS 会提示“无法验证开发者”，到「系统设置 → 隐私与安全性」最下面点「仍要打开」即可。

只装其中一个：在命令末尾加 `-s -- --only chaoxi`（或 `--only xlys`）。

> 安装脚本放在 Release 里而不是 `raw.githubusercontent.com`：国内网络常连不上后者。

## 用起来是什么样

- **菜单栏数字** = 要你动手的 + 等你一句话的。点开按「谁来动」分组：需要你动手 / 等你一句话 / AI 可以接着做 / 在等别人 / 过点了待你确认 / 已替你结掉。
- 每件事可以 **完成**（朝夕里的那条一起勾上）、**不用做**（只在心里有数里记）、**交给 AI**（装了 Claude Code 时）。都能撤销。
- 朝夕里来的事，改时间回朝夕改；从其他来源（邮箱、文件、AI 扫描）收进来的事可以 **改期**（今晚 / 明天 / 本周末 / 下周一 / 选日期）= 排进朝夕那一天，提醒由朝夕发。
- 菜单栏里的「问一句」可以随口问某件事在不在；右下角按钮打开完整页面（本机 `http://127.0.0.1:47817/`）。
- 心里有数每 30 分钟读一次朝夕；点「刷新」立即读。

## 每天的 AI 扫描（可选）

装了 Claude Code 并登录过的话，可以让它每天早上替你过一遍：把每件事推进到「你只需做最后一步」（能起草的先起草，存在本机），排出「今天的路线」，有证据已经办完的替你了结。

```sh
# 打开（默认每天 07:30），关闭，看状态，马上跑一次
/usr/bin/python3 ~/Applications/心里有数.app/Contents/Resources/engine/scripts/ai_scan.py enable [--at 08:00]
/usr/bin/python3 ~/Applications/心里有数.app/Contents/Resources/engine/scripts/ai_scan.py disable
/usr/bin/python3 ~/Applications/心里有数.app/Contents/Resources/engine/scripts/ai_scan.py status
/usr/bin/python3 ~/Applications/心里有数.app/Contents/Resources/engine/scripts/ai_scan.py run
```

AI 只读你打开的来源、只写本机数据目录：不发消息、不提交、不写朝夕（改朝夕只在你点按钮时发生）。菜单栏里某件事点「交给 AI」，也是用同一个 `claude` 在后台起草，做完回到菜单栏给你看。

## 数据和隐私

- 所有数据只在这台 Mac：`~/Library/Application Support/心里有数/`（总账、状态、扫描记录、草稿）。仓库和应用里没有任何个人数据。
- 本机服务只监听 `127.0.0.1`。
- 朝夕的数据在 `~/Library/Application Support/Chaoxi/`，心里有数只通过朝夕的本机命令行接口读写，不直接改它的文件。

## 接更多来源（进阶）

配置文件是 `~/Library/Application Support/心里有数/config.json`（没有就新建，只写要改的键）。默认只开朝夕，其余要自己打开：

```json
{
  "sources": {"chaoxi": true, "mail": true, "files": true},
  "school_dirs": ["/Users/你/Documents/作业"],
  "me_names": ["你的名字", "你的昵称"],
  "dom_hints": [["学校", "实验|考试|作业"], ["实习", "实习|周报"]]
}
```

| 来源 | 键 | 说明 |
| --- | --- | --- |
| 朝夕 | `chaoxi` | 默认开。自动找 `~/Applications` 或 `/Applications` 下的朝夕；装在别处时写 `chaoxi_bin`。 |
| 邮箱 | `mail` | 只读本机「邮件」应用的索引（要先在「邮件」里加好账号，并给运行服务的程序「完全磁盘访问权限」）。 |
| 本机文件夹 | `files` | 读 `school_dirs` 里 48 小时内改过、文件名带「待核对」「初稿」等标记的文件。 |
| 飞书妙记 | `minutes` | 需要飞书的 `lark-cli` 命令行工具并登录；`lark_account` 写账号名。 |
| 待决清单 / 事项卡 | `assistant` | 读你自己的 Markdown 待决清单和事项卡目录，见 `scripts/xlys.py` 里 `assistant` 的注释。 |

所有键和默认值见 [`scripts/xlys.py`](scripts/xlys.py) 的 `DEFAULT_CONFIG`。AI 扫描的说明在 [`prompts/`](prompts/)；想改成自己的版本，复制到 `~/Library/Application Support/心里有数/prompts/` 再改，有它就不用仓库里那份（你的版本不会进仓库）。

## 从源码构建

需要 macOS 15+ 和 Xcode Command Line Tools，不需要 Xcode 工程。

```sh
./macapp/scripts/build.sh            # 产出 macapp/build/心里有数.app（通用二进制，内置引擎，ad-hoc 签名）
./macapp/scripts/package.sh          # 打成发布用的 In-the-Know-<版本>.zip
python3 -m unittest discover -s tests  # 测试，全部是合成数据
```

用源码目录跑服务（改了代码马上生效）：菜单栏「设置」里把「项目目录」改成本仓库目录；或者双击 `打开心里有数.command` 在浏览器里用。

代码结构：`scripts/collect.py` 确定性采集 · `merge.py` 合并总账 · `brief.py` 菜单栏分组简报 · `duty.py` 值班简报 · `settle.py` 有证据的自动了结 · `dispatch.py` 交给 AI · `ai_scan.py` 每天的 AI 扫描 · `serve.py` + `app.py` 本机服务 · `xlys.py` 公共规则与配置 · `web/` 完整页面 · `macapp/` 菜单栏应用（Swift）。

## 许可

[MIT](LICENSE)
