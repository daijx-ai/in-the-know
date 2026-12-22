# 心里有数 · In the Know

一个常驻 Mac 菜单栏的个人值班台：把挂在脑子里的事收进一本总账，告诉你「到什么时候之前，哪几件要你动手，其他都不用想」。

最常见的用法：你的 Claude Code 已经能读微信了。装上它，它每天替你读一遍，把群里 @ 你的、你答应过的、快截止的，收成菜单栏里的几件事。

## 安装

打开「终端」，粘贴这一行回车：

```sh
curl -fsSL https://github.com/daijx-ai/in-the-know/releases/latest/download/install.sh | bash -s -- --only xlys
```

装好后点菜单栏图标 → **「开始接入」**。它会打开终端，由 Claude Code 一步步带你做完：找到你已经装好的微信读取工具、把群分成「逐条看／只看截止和点名／不看」、定每天几点读、真跑一次给你看结果。以后要改，在「设置 → 来源」里再点一次。

需要：macOS 15 或更新；[Claude Code](https://claude.com/claude-code) 已登录；Claude Code 里已经有一个能读微信的只读工具（心里有数不带这个工具，也不直接碰微信的数据）。

### 要不要一起装朝夕

不装也完全能用：完成、不用做、改期、到点提醒都在菜单栏里。

**[朝夕（Dawn to Dusk）](https://github.com/daijx-ai/dawn-to-dusk)** 是一个日程应用，适合本来就想排时间表的人。两个都装时会联动：前几天过了点还没勾掉的日程会收进来问你；在任何一边点「完成」、改时间，另一边跟着变。想一起装就去掉命令末尾的 `-s -- --only xlys`；以后想加，用 `--only chaoxi` 单独装，装上就自动联动。

### 安装命令做了什么

1. 检查系统（macOS 15 或更新，Apple 芯片和 Intel 都可以）；
2. 如果这台 Mac 还没有苹果的「命令行开发者工具」（心里有数要用里面自带的 python3），弹出安装窗口——点「安装」，装完再运行一次上面那行；
3. 从 GitHub Release 下载应用，装到 `~/Applications`（旧版本会先放进废纸篓），打开它们，并把心里有数设成登录时启动；
4. 两个都装、又检测到 Claude Code 时，问你要不要打开每天的 AI 扫描（可以先不开）。

装完第一次打开，macOS 会问能不能发通知，点允许。装了朝夕又想让它开机自动打开：朝夕「设置 → 其他」里打开「登录后打开朝夕」。

> 应用没有经过苹果公证。用上面的命令安装不会被拦；如果你拿到的是 zip（别人发给你，或从网页下载），解压后双击，macOS 会提示“无法验证开发者”，到「系统设置 → 隐私与安全性」最下面点「仍要打开」；再打开时它会问要不要移到「应用程序」，点一下就好。

> 安装脚本放在 Release 里而不是 `raw.githubusercontent.com`：国内网络常连不上后者。

## 用起来是什么样

- **菜单栏数字** = 要你动手的 + 等你一句话的。点开按「谁来动」分组：需要你动手 / 等你一句话 / AI 可以接着做 / 在等别人 / 过点了待你确认 / 已替你结掉。
- 每件事可以 **完成**、**不用做**、**改期**（今晚 / 明天 / 本周末 / 下周一 / 选日期）、**交给 AI**（在后台起草，做完给你看）。前三个都能撤销。
- 装了朝夕时：完成和不用做会把朝夕里对应的那条一起勾上；改期 = 排进朝夕那一天，提醒由朝夕发；反过来在朝夕里勾掉、改时间、删掉，这里也跟着变。朝夕清单里没有日期的事，请在朝夕里给它排日期。
- 菜单栏里的「问一句」可以随口问某件事在不在；右下角按钮打开完整页面（本机 `http://127.0.0.1:47817/`）。
- ↻：装了朝夕的，立即重读朝夕（平时每 30 分钟读一次）；只接了微信的，立即重读微信（要几分钟到十几分钟，一小时内刚读过就不重复）。

## 每天的 AI 扫描

微信就是在这里读的。它每天到点替你过一遍：读新消息，把每件事推进到「你只需做最后一步」（能起草的先起草，存在本机），排出「今天的路线」，有证据已经办完的替你了结。

```sh
# 「开始接入」会替你打开。想自己来：打开（默认每天 07:30，可以写多个时间），关闭，看状态，马上跑一次
/usr/bin/python3 ~/Applications/心里有数.app/Contents/Resources/engine/scripts/ai_scan.py enable [--at 07:30,18:30]
/usr/bin/python3 ~/Applications/心里有数.app/Contents/Resources/engine/scripts/ai_scan.py disable
/usr/bin/python3 ~/Applications/心里有数.app/Contents/Resources/engine/scripts/ai_scan.py status
/usr/bin/python3 ~/Applications/心里有数.app/Contents/Resources/engine/scripts/ai_scan.py run
```

AI 只读你打开的来源、只写本机数据目录：不发消息、不提交、不写朝夕（改朝夕只在三种情况：你点了按钮、有证据表明事情已办完、有考试排期时放今明两天的复习块）。微信工具只放行你配置里逐个点名的只读工具，名字里带发送、删除、标记这类动作的一律不放行。电脑在那个时间睡着的话，醒来会补跑。菜单栏里某件事点「交给 AI」，也是用同一个 `claude` 在后台起草，做完回到菜单栏给你看。

## 考试周（可选）

在 Claude Code 里说一句“照 `~/Applications/心里有数.app/Contents/Resources/engine/prompts/study.md` 帮我排期末”（从源码跑的换成源码目录），把考试时间和复习资料告诉它。它会把每门拆成 45 分钟左右一块，写清看哪几页、做到什么算完。之后菜单栏每天只给你当天那几块，装了朝夕的会把今明两天的放进朝夕：

- 做完点一下（在朝夕里勾也算）；晚上 9 点半问一句做到哪了。
- 没做完的自动排到后面，不算逾期；你自己挪过日子的不会被改回去。
- 每天几块按你最近实际做完的量调。实在排不下时先丢分值最小的，并告诉你丢了哪几块。

考完自动收起来。

## 在手机上看（可选）

可以让 Mac 每 20 分钟把菜单栏那几组事和朝夕这 7 天做成一张手机页，放到你自己的 Cloudflare 上（免费额度够用）。页面内容在 Mac 上加密，Cloudflare 只存密文；手机浏览器输一次口令就能看，加到桌面后点图标打开。电脑合上后显示最后一版，页头写着截至几点。完成、改期仍回电脑上做。

需要：这个仓库的一份源码（`git clone https://github.com/daijx-ai/in-the-know.git`，下面的命令都在源码目录里跑；定时任务直接跑这份目录里的脚本，别删也别挪）；Node 22.19 或更新（用 `npx` 跑 Cloudflare 的 `wrangler`）；一个托管在 Cloudflare 上的域名，手机页用它下面一个还没被占用的子域名。

```sh
T="$HOME/Library/Application Support/心里有数/phone-worker/wrangler.toml"
mkdir -p "$(dirname "$T")" && cp cloud/wrangler.example.toml "$T"   # 改掉里面三处 <...>
npx wrangler login
npx wrangler kv namespace create FILES                              # 把打印的 id 填进 wrangler.toml
npx wrangler deploy -c "$T"
python3 scripts/snapshot.py setup --url https://phone.example.com   # 生成口令和上传令牌，存进钥匙串
security find-generic-password -s "心里有数 手机页" -a upload-token -w | tr -d '\n' | npx wrangler secret put UPLOAD_TOKEN -c "$T"
python3 scripts/snapshot.py run && python3 scripts/snapshot.py enable   # 先传一次，再打开定时
```

然后在 Mac 上打开 `http://127.0.0.1:47817/phone`，照页面上的三步做：手机扫码打开，添加到桌面，从桌面图标打开后输一次口令。

- `snapshot.py status` 看上次上传结果；配对页也会写，很久没传上去会标红并写原因。
- `snapshot.py rotate` 换口令：手机丢了或口令被别人看到时用，之后传上去的版本旧口令打不开。
- `snapshot.py password` 改用自己定的口令（按提示输入）。加密页谁都能下载回去离线猜，名字、生日这类好记的口令能被猜出来；越长越安全。
- `snapshot.py disable` 关掉定时。云上还留着最后一版密文，要删干净就 `npx wrangler delete -c "$T"`，再删掉 KV 命名空间（`npx wrangler kv namespace delete --namespace-id <id>`）。

## 数据和隐私

- 所有数据只在这台 Mac：`~/Library/Application Support/心里有数/`（总账、状态、扫描记录、草稿）。仓库和应用里没有任何个人数据。打开了「在手机上看」时，手机页在 Mac 上加密后传到你自己的 Cloudflare，云上只有密文。
- 本机服务只监听 `127.0.0.1`。
- 朝夕的数据在 `~/Library/Application Support/Chaoxi/`，心里有数只通过朝夕的本机命令行接口读写，不直接改它的文件。

## 接更多来源（进阶）

微信和下面这些都可以让「开始接入」带你配。想自己改：配置文件是 `~/Library/Application Support/心里有数/config.json`（没有就新建，只写要改的键）。默认只开朝夕（没装就跳过），其余要自己打开：

```json
{
  "sources": {"chaoxi": true, "mail": true, "files": true},
  "school_dirs": ["/Users/你/Documents/作业"],
  "me_names": ["你的名字", "你的昵称"],
  "dom_hints": [["学校", "实验|考试|作业"], ["工作", "周报|客户"]]
}
```

| 来源 | 键 | 说明 |
| --- | --- | --- |
| 朝夕 | `chaoxi` | 默认开，没装自动跳过。自动找 `~/Applications` 或 `/Applications` 下的朝夕；装在别处时写 `chaoxi_bin`。 |
| 邮箱 | `mail` | 只读本机「邮件」应用的索引（要先在「邮件」里加好账号，并给运行服务的程序「完全磁盘访问权限」）。 |
| 本机文件夹 | `files` | 读 `school_dirs` 里 48 小时内改过、文件名带「待核对」「初稿」等标记的文件。 |
| 飞书妙记 | `minutes` | 需要飞书的 `lark-cli` 命令行工具并登录；`lark_account` 写账号名。 |
| AI 对话 | `chats` | 每日读取 `chat_providers` 指定的 `personal`、`company` 或 `neon`。前两者读取最近 7 天的本地用户会话，可用 `chat_archives` 按账号指定归档目录。Neon 用 Orca History 列举最近会话，按本机可见消息逐条核对时间。只能取会话尾部时标记不完整。线索只作核对用。 |
| 学习通 | `xxt` | 在 Yab 登录后，配置 `me_names`、`xxt.space` 和可选的 `xxt.course_counts`（学期与已知课程数）。每天只读所选学期的作业和考试列表。空作业页用本机 Vision 核实。未登录、课程或列表不完整时报告缺口。小组作业需另核组员回执。 |
| 微信 | `wechat` | 由每天的 AI 扫描用你自己的只读工具来读。`wechat.tools` 逐个写工具名，`wechat.how` 写它怎么用，`wechat.tiers` 写每个群怎么看，`wechat.skip_chats` 写不想让 AI 看的人和群；接入步骤见 [`prompts/setup.md`](prompts/setup.md)。读不全时只记读到哪，恢复后接着补。 |
| 公司分工 | `company` | 每日只读公司飞书分配给本人的任务，并按 `work_meetings` 指定的标题关键词核对妙记逐字稿。需要配置 `lark_cli`、录音账号、`me_names` 并启用录音。 |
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

代码结构：`scripts/collect.py` 确定性采集 · `merge.py` 合并总账 · `brief.py` 菜单栏分组简报 · `duty.py` 值班简报 · `settle.py` 有证据的自动了结 · `dispatch.py` 交给 AI · `ai_scan.py` 每天的 AI 扫描 · `snapshot.py` 手机页（云端程序在 `cloud/`）· `serve.py` + `app.py` 本机服务 · `xlys.py` 公共规则与配置 · `web/` 完整页面 · `macapp/` 菜单栏应用（Swift）。

## 许可

[MIT](LICENSE)
