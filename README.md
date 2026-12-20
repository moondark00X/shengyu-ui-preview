# 声屿 · UI 本地开发副本

这是性能优化前的界面快照。模板、CSS、JavaScript、图表和封面与当时的正式版一致。随附 47 份歌单、2,703 首歌曲、7,497 条去掉作者标识的公开短评。仅供小组课程开发，请勿公开再分发。

## 启动

推荐 Python 3.11 或 3.12。先完整解压 ZIP，进入有 start.py 的目录。Windows 双击 `start.cmd`，也可在终端运行 `python start.py`。macOS 或 Linux 使用 `python3 start.py`。首次启动需联网从 PyPI 安装依赖，之后可离线运行。

打开 http://127.0.0.1:8000/ 。如有端口冲突，运行 `python start.py --port 8010` 并改用 8010。终端保持开启，Ctrl+C 停止。访问 /health 应显示 preview 与 ready。

## 本地联调

1. 本地注册新账号，填写偏好，打开歌单评分。刷新后到“我的评分”核对结果。正式站的账号、密钥和用户行为均未复制。
2. 访问 /recommendations、/analytics 和 /recommendations/demo，检查正常、空数据和模拟展示状态。封面和 ECharts 已随包提供，只有手动选择外部音乐链接才会离开本站。
3. 入口只绑定本机，使用 instance/preview.sqlite3。无需配置 MySQL 或云服务。不要使用真实账号密码。运行 `python start.py --check` 可在临时库执行回归测试。

## 改界面与交回方案

- 页面模板在 music_app/templates，公共布局在 base.html，组件在 components.html，异步列表在 fragments。
- 样式与交互在 music_app/static/styles.css、app.js 和 charts.js。保留接口路径、表单字段、data-* 属性、CSRF 及键盘操作。修改模板后刷新，修改 Python 后重启。
- 建议检查 390 和 1440 像素宽度。把修改的 templates 和 static 文件按相对路径打包，附上截图和变动说明。仅在个人电脑修改，无需推送。请勿打包 .venv、instance、.git 或任何密码。
