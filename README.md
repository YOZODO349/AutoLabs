# AutoLab

在安卓手机上自动做手游每日任务的小工具：**只看屏幕、点屏幕**，不改游戏数据、不读游戏内存、不抓包。
游戏开在后台的一块虚拟屏上跑，不占你的手机屏幕，也不出声。

> ## ⚠ 使用前必读
>
> - **自动化脚本违反绝大多数游戏的用户协议，可能导致封号。风险由使用者自己承担。**
> - 本仓库是**引擎本体**，不包含任何游戏的截图、美术资源或流程脚本（「游戏包」）。游戏包要另外安装，见下面「游戏包」。
> - 目前是**测试版**：只在少数机型上验证过，默认**不会自己到点运行**，要你在面板里手动开始或手动打开定时。
> - 本项目与任何游戏厂商无关，不提供充值、抽卡、购买类的自动操作；花游戏内货币的选项默认全部关闭。

## 它怎么工作

```
手机 App（外壳，WebView 面板 + 前台服务）
   └─ 通过 Shizuku 以 shell 身份启动引擎（Python，跑在 /data/local/tmp/gamepilot）
        ├─ scrcpy-server 建一块后台虚拟屏，游戏开在上面
        ├─ 取画面 → 模板匹配（OpenCV）+ 文字识别（RapidOCR）→ 判断在哪一页
        └─ input tap / swipe 点屏幕，按「游戏包」里写的流程一步步做
```

- 每一步都靠游戏里的次数、红点判断做没做，所以重跑、续接都不会重复消耗。
- 面板默认不显示游戏画面，只有进度、数字和日志（「实时画面」要自己在设置里打开，只在本机显示、不存盘）。出问题时把那一刻的画面和日志压成一个 zip「故障包」，面板上一键导出
  （存到手机「下载/AutoLab/」），不用打开看，直接发给维护游戏包的人或贴到 Issues。
- 第一次打开面板有新手指引，随时能跳过；以后点右上角「?」再看。
- 程序里不接任何 AI 接口、不联网上传任何东西、不保存任何账号密码。面板只监听本机 `127.0.0.1`。

## 已验证的机型

| 机型 | 系统 | 状态 |
|---|---|---|
| Redmi K60 至尊版（23078RKD5C） | HyperOS 2 / Android 15 | 每天在用 |
| REDMI K90（2510DRK44C） | HyperOS 3 / Android 16 | 装得上、面板正常，没整轮跑过 |

其他机型都算**实验性**。要求：Android 11 及以上、arm64。

## 安装（手机）

AutoLab 本身不需要 root，也不需要电脑，但要靠 **Shizuku**（免费、开源）在后台开游戏、点屏幕。新手机上一般没有它，要先装。

1. **装 Shizuku**（任选一个地方下载，都是官方的）：
   - 官网：<https://shizuku.rikka.app/zh-hans/download/>
   - GitHub：<https://github.com/RikkaApps/Shizuku/releases>（下载最新版里的 `shizuku-*.apk`）
   - 也可以在 Google Play 搜「Shizuku」
2. **启动 Shizuku**：打开 Shizuku，选「通过无线调试启动」，第一次要先配对，按官方图文教程做一遍（约 3 分钟）：
   <https://shizuku.rikka.app/zh-hans/guide/setup/>。小米 / POCO 要在「开发者选项」里另外打开「USB 调试（安全设置）」。
3. **装 AutoLab**：从本仓库的 Releases 下载 APK 安装，核对发布页写的 SHA-256。
4. **打开 AutoLab**：准备页会一步一步带你做——没装 Shizuku 时给出上面两个下载按钮，装了没启动时给「打开 Shizuku」和教程，
   启动了再点「授权 Shizuku」选「始终允许」。之后 App 自己装好引擎（约 1 分钟）进入面板。
5. 在面板「定时」页做一遍环境检查（电池白名单、精确闹钟、通知），按提示修。
6. **先在手机上装好游戏、自己登录一次**。没装游戏时面板顶上会显示「未装游戏」，到点运行也会直接停下并说明原因。
7. 安装游戏包（见下一节），在「任务」页勾要做的项目，先点一次「开始」看它跑。

必须知道的限制：

- **手机不能设锁屏密码 / 图案 / 指纹锁屏**。小米等机型在锁屏时点击送不进后台虚拟屏；程序会在开跑前亮屏、划掉锁屏，
  设了密码就划不掉，任务会全部失败。不能接受的话请不要用定时模式，只在解锁状态下手动跑。
- **Shizuku 会掉线**：手机重启、插拔 USB 线（小米会重启 adbd）之后要回 Shizuku 里重新点「启动」。掉线后 AutoLab 起不来引擎。
- 手机要一直插着充电；跑任务时会比平时热。
- 游戏在虚拟屏上按 1920×1200 显示；点「接管」可以把游戏原样搬到手机屏幕上自己玩，「交还」再搬回去。

## 游戏包

一个游戏 = `packs/<名字>/` 一个目录：

| 文件 | 作用 |
|---|---|
| `flow.yaml` | 有哪些段、每段有哪些步、每天几点跑、面板上有哪些选项 |
| `tasks.py` | 每一段具体怎么看、怎么点 |
| `templates/` + `templates.yaml` | 用来认页面的小截图和它们出现的位置 |

仓库里只带一个什么都不花、只打开系统「设置」的示例包 `packs/example`，用来看结构和试跑。
怎么写自己的游戏包见 [`docs/PACKS.md`](docs/PACKS.md)。

游戏一更新（换活动、换界面）游戏包就可能失效，这是这类工具的常态：谁维护那个游戏包，谁来跟。

## 从源码运行 / 开发

```bash
uv sync
uv run pytest -q                     # 离线测试，不需要手机
uv run python -m gamepilot.app --pc  # 电脑上跑引擎，经 adb 操控手机（面板 http://127.0.0.1:47820）
```

- 电脑模式的设备配置：把 `config/device.example.yaml` 复制成 `config/device.yaml` 改一下。
- 打手机 App：见 [`android/README.md`](android/README.md)（Python 运行环境要自己在 Termux 里打包，仓库里不带）。

## 目录

```
src/gamepilot/      引擎、面板（app.py + panel.html）、设备层（adb / scrcpy 视频流）
packs/example/      示例游戏包
android/            手机 App（Java，无 androidx）
vendor/             scrcpy-server（Apache-2.0，带一个不抢焦点的补丁，见 tools/scrcpy/）
tools/              开发用的小脚本
tests/              离线测试
```

## 许可

[AGPL-3.0](LICENSE)（和 [MaaEnd](https://github.com/MaaEnd/MaaEnd) 一样）。用到的第三方组件和它们的许可见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。
