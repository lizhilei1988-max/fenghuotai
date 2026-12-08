# 参与贡献

感谢你愿意让烽火台变得更好！提 Issue、改文档、修 bug、加功能都欢迎。

## 提 Issue 之前

- 先搜一下 [Issues](https://github.com/lizhilei1988-max/fenghuotai/issues) 里有没有人提过。
- 部署问题先看 [AGENTS.md 第十节](AGENTS.md#10-出问题时先看这里)。
- **不要贴出任何密钥、token、WxPusher UID、飞书群 ID 或群聊内容。** 贴日志前请先检查一遍。

## 开发环境

```bash
git clone https://github.com/lizhilei1988-max/fenghuotai.git
cd fenghuotai
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python tests/run_all.py      # 全部离线测试，不需要密钥
```

代码结构、历史命名、数据文件夹的布局见 [docs/开发说明.md](docs/开发说明.md)。

## 提交 Pull Request

1. 从 `main` 拉一个新分支，一个 PR 只做一件事。
2. 改完跑一遍 `python3 tests/run_all.py`，全部通过。新功能请在 `tests/` 里补测试（用模拟数据，不要依赖真实账号）。
3. 用户能看到的文字（推送、页面、日志提示、文档）请用平实的中文，少用术语。
4. 不要提交 `config.toml`、数据库、日志、群聊内容或任何密钥。
5. 在 PR 里说明改了什么、为什么改；GitHub Actions 会自动跑测试。

## 想加新的信息来源？

在 `monitor/collectors/` 里新建一个类继承 `Collector`，实现 `enabled()` 和 `run()`，用 `self.save(item)` 入库，再在 `monitor/scheduler.py` 里注册轮询间隔。请遵守数据来源的服务条款，**不要绕过反爬、验证码或防火墙**。

## 行为准则

参与本项目即表示你同意遵守 [行为准则](CODE_OF_CONDUCT.md)。
