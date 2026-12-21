# 声屿 · SHENGYU

支持音乐歌单发现、歌曲与歌手搜索、个人偏好、五星评分、可解释混合推荐与数据可视化的 Web 应用。

技术栈：Python、Flask、SQLAlchemy、SQLite（默认本地模式）、MySQL（可选）、HTML/CSS/JavaScript、ECharts。

## 本地启动

推荐安装 Python 3.11 或 3.12。下载本仓库完整文件，在项目根目录打开终端。

Windows 可双击 `start.cmd`，或执行：

```powershell
python start.py
```

macOS/Linux 使用 `python3 start.py`。首次启动自动创建独立虚拟环境 `.venv` 并从 PyPI 安装依赖，初始化本地数据库与模拟评价。此后可使用已有依赖离线运行主要功能。

浏览器访问 [http://127.0.0.1:8000/](http://127.0.0.1:8000/)。退出时在终端按 Ctrl+C。如果端口冲突，运行 `python start.py --port 8010` 并访问 8010 端口。Windows PowerShell 也可执行 `.\启动声屿.ps1`。

本地启动脚本隔离外部应用配置，账户、问卷、评分及搜索保存在本机 `instance/preview.sqlite3`。每台电脑独立注册本地账号。应用和数据库无需云服务。主动使用音乐播放器或重新采集数据需要相应第三方网络；封面、图表、检索、评分、推荐和分析均使用本地资源。

| 命令 | 含义 |
|---|---|
| `python start.py` | 真实歌单的本地预览 |
| `python start.py --mode demo` | 独立合成数据与模拟用户 |
| `python start.py --check` | 自动化测试（临时数据库） |

也可使用自己的本地 MySQL 8.0/8.4。安装后执行 [建库脚本](scripts/create-mysql.sql)，初始化自己的数据库账号和权限，运行：

```powershell
python start.py --check
$env:MUSIC_DATABASE_URL = 'mysql+pymysql://your_user:your_password@127.0.0.1:3306/music_gallery?charset=utf8mb4'
.\.venv\Scripts\python.exe -m music_app --mode mysql
```

连接地址中的特殊字符需要 URL 编码。Linux/macOS 使用对应的 `.venv/bin/python` 和 shell 环境变量设置方法。

## 功能

- 首页动态精选和目录探索、分类筛选。
- 歌单、标签、创建者、曲名和歌手查询；歌曲去重、分页与定位。
- 歌单完整曲目与公开短评、按需展开评论。
- 用户注册、登录、偏好问卷、五星评分及修改。
- 热度、TF-IDF 内容推荐、User-CF、Item-CF 与混合推荐，展示得分及理由；本地 `/recommendations/demo` 提供独立模拟评分演示。
- 分类与标签、热门歌单、曲目数量、评分、搜索热词及算法比较六类图表。
- 经核验的曲目提供网易云官方播放器，点击后由浏览器直接加载；可播状态受授权及网络条件影响。

## 源码阅读顺序

| 路径 | 职责 |
|---|---|
| `start.py` / `music_app/__main__.py` | 独立环境、应用启动和初始化 |
| `music_app/__init__.py` | Flask 应用工厂、路由注册、安全头 |
| `music_app/models.py` / `db.py` | 数据模型、数据库连接与事务 |
| `music_app/collect.py` / `ingest.py` | 数据采集、校验、清洗与导入 |
| `music_app/auth.py` / `passwords.py` / `login_limit.py` | 注册、登录、密码、会话与限流 |
| `music_app/web.py` / `services.py` | 页面、API、搜索、评分、推荐调用和图表数据 |
| `music_app/preferences.py` / `recommend.py` | 标签映射、用户画像与推荐算法 |
| `music_app/evaluate.py` / `demo.py` | 实验划分、指标、模拟评分 |
| `music_app/templates/` / `static/` | 页面模板、样式、交互、图表与静态资源 |
| `music_app/performance.py` | 公共数据缓存、资源版本 |
| `scripts/` | 补齐曲目、采集及合并短评、MySQL 建库 |
| `data/netease_final.json` | 可复现的公开歌单样例 |
| `tests/` | 自动化测试与 Edge 浏览器回归 |

核心调用链：浏览器 → Flask 路由 → 业务服务 → SQLAlchemy/数据库 → 推荐引擎或统计 → 模板与 JSON → 浏览器更新。

数据库共有 13 张表。歌单和歌曲通过 `playlist_song_map` 多对多关联。每个用户对同一歌单只有一条当前 `user_ratings`，评分事件另存 `rating_events`。公开评论与本站账户独立。

## 数据和评价

本地样例包含 47 份歌单、2,703 首去重歌曲、2,804 条关联、7,497 条公开评论、47 张本地封面；分发版移除了评论者标识。公开统计与评论为采集快照。可播映射包括 1,103 首已核验歌曲。

算法在 `recommend.py` 实现。热度基于 log1p 和归一化，内容使用 TF-IDF 和余弦相似度，用户协同使用 Pearson，歌单协同使用 Adjusted Cosine。混合默认权重为内容 0.35、User-CF 0.25、Item-CF 0.25、热度 0.15，评分稀疏回退内容与热度。排除已评歌单，返回 Top-10。

模拟结果与快照位于 `artifacts/evaluation/`。运行本地实例后可在分析页查看结果。本地样例没有导入外部注册用户或评分记录。

## 采集与导入

先运行过 `python start.py` 安装依赖。以下 PowerShell 示例使用 preview，连接本机数据库。请使用本地终端环境，确保没有遗留外部数据库地址。

```powershell
$env:MUSIC_APP_MODE = 'preview'
Remove-Item Env:MUSIC_DATABASE_URL -ErrorAction SilentlyContinue
$out = "data/collected/sample-$(Get-Date -Format yyyyMMdd-HHmmss).json"
.\.venv\Scripts\python.exe -m flask --app music_app collect --id 14303468640 --category 流行 --limit 1 --comment-songs 1 --out $out
```

输出为新的 JSON 文件，采集使用公开接口、限速、有限重试及请求记录。可检查内容后导入：

```powershell
.\.venv\Scripts\python.exe -m flask --app music_app init-db
.\.venv\Scripts\python.exe -m flask --app music_app import-data $out
.\.venv\Scripts\python.exe -m flask --app music_app evaluate --synthetic
```

导入会更新已有 ID，若已有本地数据库，建议先备份。还可通过 `--discovery-file data/discovery_ids.json` 批量获取公开歌单。

## 测试

```powershell
python start.py --check
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m tests.browser_smoke
```

浏览器测试使用本机 Microsoft Edge 和临时 SQLite。先运行自动化测试，再验证注册、问卷、搜索、评分、推荐、数据分析及多种屏幕宽度。