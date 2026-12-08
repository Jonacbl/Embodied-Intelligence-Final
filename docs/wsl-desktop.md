# 在 Windows 上打开 WSL Ubuntu 图形桌面

本机已安装 WSL 和 Ubuntu 24.04，Ubuntu 使用 `systemd`。下面安装 XFCE 桌面和 xrdp，再用 Windows 的「远程桌面连接」打开完整的 Linux 桌面。安装的软件和用户文件均保存在 Ubuntu 发行版的虚拟磁盘内。

## 1. 在 Ubuntu 终端安装和配置

从 Windows 开始菜单打开 **Ubuntu 24.04**。以下命令在 **Ubuntu 终端**运行：

~~~bash
sudo apt update
sudo apt install -y xfce4 xrdp xorgxrdp dbus-x11
~~~

配置远程登录后启动 XFCE。如果已有 `~/.xsession`，以下命令会先备份再更新：

~~~bash
if [ -f ~/.xsession ]; then
  cp -a ~/.xsession ~/.xsession.before-xrdp
fi
printf 'unset SESSION_MANAGER DBUS_SESSION_BUS_ADDRESS WAYLAND_DISPLAY\nexport GDK_BACKEND=x11\nexec startxfce4\n' > ~/.xsession
~~~

给 xrdp 读取系统 TLS 证书所需的组权限，并让它在 Ubuntu 的 IPv4 接口上监听 `3390`。这台电脑使用 WSL 的 NAT 模式，Windows 可以直接通过 Ubuntu 的私有 IP 连接。

~~~bash
sudo adduser xrdp ssl-cert
sudo sed -i.bak -E 's~^port=(3389|tcp://127\.0\.0\.1:3390)$~port=tcp://:3390~' /etc/xrdp/xrdp.ini
sudo systemctl restart xrdp
sudo systemctl is-active xrdp
whoami
~~~

预期服务状态显示 `active`。`whoami` 输出的是待会登录桌面使用的 Ubuntu 用户名。先保持 Ubuntu 终端开着。

## 2. 从 Windows 打开图形桌面

1. 在 Windows PowerShell 执行 `wsl -d Ubuntu-24.04 -- hostname -I`，查看 Ubuntu 当前 IP。WSL 重启后 IP 可能变化。
2. 按 **Win + R**，输入 `mstsc` 并回车。
3. 在「计算机」字段填写 **Ubuntu 的 IP 加 `:3390`**。例如 `172.23.32.161:3390`。本机实测可以通过 Ubuntu 的私有 IP 连通该端口。
4. 在 xrdp 登录窗口中，**Session 选 `Xorg`**，输入在 Ubuntu 初始化时创建的用户名和密码。登录后会看到 XFCE 的桌面、应用菜单和文件管理器。

桌面和 Ubuntu 终端使用同一个 Linux 主目录。以后需要打开桌面时，先启动 Ubuntu，再按本节连接即可。

## 3. 如果连接失败

- **提示无法连接**。先重新查看 Ubuntu 的 IP。在 Ubuntu 执行 `sudo systemctl status xrdp --no-pager` 和 `ss -ltn 'sport = :3390'`，确认服务运行且监听 `0.0.0.0:3390`。然后在 Windows PowerShell 执行 `Test-NetConnection <Ubuntu的IP> -Port 3390`，把占位符替换成实际 IP。此机的 Windows `127.0.0.1:3390` 转发实测未连通。
- **进到登录页面但认证失败**。在 Ubuntu 运行 `whoami` 确认账户名，使用该账户的 Ubuntu 密码。登录窗口保持 `Xorg`。
- **登录成功但黑屏**。执行 `grep -E 'cannot open display|wayland-0' ~/.xsession-errors`。如果日志显示 XFCE 组件试图打开 `wayland-0`，确认 `~/.xsession` 在启动 XFCE 前写了 `export GDK_BACKEND=x11`。修改后从 XFCE 菜单注销旧会话，再重新登录。只关闭远程窗口会保留旧会话，重连时可能继续使用它。
- **登录后马上退出**。执行 `sudo journalctl -u xrdp -u xrdp-sesman -n 50 --no-pager`，并检查 `~/.xsession-errors`。

[微软 WSL 网络与 localhost 访问说明](https://learn.microsoft.com/windows/wsl/networking) · [xrdp 官方项目](https://github.com/neutrinolabs/xrdp)
