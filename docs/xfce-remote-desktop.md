# 用 XFCE 图形桌面打开 Ubuntu 项目

这份教程适用于使用 Windows 上的 WSL2 / Ubuntu 24.04 的同学。XFCE 提供完整的 Linux 桌面，可用文件管理器打开项目、浏览相机截图，也可用桌面里的终端运行实验。

## 1. 首次安装 XFCE 和 xrdp

如果已经可以登录 XFCE，直接看第 2 节。首次使用时，先在 Windows 打开 Ubuntu 终端并安装桌面和远程登录组件。

```bash
sudo apt update
sudo apt install -y xfce4 xrdp xorgxrdp dbus-x11
```

接着配置 `~/.xsession` 启动 XFCE，并将 xrdp 端口设为 `3390`。按原指南执行后续配置，再确认服务已启动。[WSL 图形桌面安装与配置](wsl-desktop.md#1-在-ubuntu-终端安装和配置)

```bash
systemctl is-active xrdp xrdp-sesman
ss -ltn 'sport = :3390'
whoami
```

两个服务应显示 `active`。记下 `whoami` 显示的 Ubuntu 用户名，登录时会用到。

## 2. 从 Windows 连进桌面

在**运行 WSL 的那台 Windows 电脑**上打开 PowerShell。如果你已经通过远程桌面连上那台 Windows 电脑，就在当前 Windows 会话里执行下面的命令。

```powershell
wsl -l -v
wsl -d Ubuntu-24.04 -- hostname -I
mstsc
```

1. 如果 `wsl -l -v` 显示了不同的发行版名称，把命令中的 `Ubuntu-24.04` 换成实际名称。
2. 在「远程桌面连接」的「计算机」栏输入上一步得到的 WSL IPv4 地址和端口，例如 `172.23.32.161:3390`。WSL 重启后请重新查询 IP。
3. 在 xrdp 登录窗口将 Session 设为 **Xorg**，填入 Ubuntu 用户名和密码。

若你是从另一台电脑远程访问，先连接运行 WSL 的 Windows 主机，再在该主机上启动 `mstsc`。上述 WSL 私有 IP 用于主机到 WSL 的连接。

## 3. 在图形界面里找到并运行项目

1. 打开 XFCE 的文件管理器（Thunar），按 **Ctrl+L**，输入项目的绝对路径后回车。本机同步的位置是 `/home/aaa/embodied-final`，即 Ubuntu 用户 `aaa` 的主目录下。其他同学可以进入自己的主目录，再打开实际存放项目的文件夹。
2. 看见 `README.md`、`src/`、`docs/` 和 `results/` 后，按 **Ctrl+Alt+T** 打开终端。下面的命令假设项目位于本用户的 `~/embodied-final`，且已按 README 安装依赖并填写 `.env)。[项目环境安装](../README.md#1-环境与安装) · [视觉 API 配置](../README.md#3-配置视觉-api)

```bash
cd ~/embodied-final
bash src/run_vision.sh --closed-loop --seed 0 --force-first-miss \
  --output "outputs/xfce-demo-$(date +%Y%m%d-%H%M%S)"
```

3. 运行结束后，在文件管理器打开项目下的 `outputs/`，进入最新的 `xfce-demo-...` 目录。根部的 `trials.csv` 记录结果，`seed_00_closed_loop/lift_1/`、`lift_2/` 和 `placement/` 分别保存抓空、重试抬起和最终放置的截图。直接打开 PNG 就能查看全局与腕部视角。

项目使用 OSMesa 离屏渲染。运行时看终端日志，运行后通过 PNG 查看仿真画面。想先看已有结果，可直接打开项目下的 [results/demo/](../results/demo/)。

## 4. 登录问题

- **无法连接。** 重新查询 WSL IP，确认 xrdp 在监听 `3390`。在 Windows PowerShell 运行 `Test-NetConnection 172.23.32.161 -Port 3390`，将示例地址替换为实际 IP。
- **可以打开登录窗口但登录失败。** 确认 Session 为 `Xorg`，用 Ubuntu 用户名和 Ubuntu 密码登录。
- **黑屏或登录后马上退出。** 查看 XFCE 的 `~/.xsession-errors` 和 xrdp 日志。改过会话设置后，从 XFCE 菜单注销并重新连接。[日志检查方法](wsl-desktop.md#3-如果连接失败)
