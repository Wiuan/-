# pxq-watch

票星球余票监控：电脑静音弹窗 + 手机 ntfy 推送。不下单、不响铃。

## 使用

```powershell
copy config.example.json config.json
# 编辑 config.json，填写自己的 ntfy_topic
python watch.py --test-notify   # 测推送
python watch.py                 # 开始监控
```

`config.json` 含推送 topic，已加入 `.gitignore`，不会提交。
