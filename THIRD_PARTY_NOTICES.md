# 第三方说明

## 项目素材

`tracktool/ui/assets/tracking_search.png` 与 `tracktool/ui/assets/tracking_fail.png` 是为本项目绘制的原创小船图形，不包含第三方角色、截图、水印或外部图片素材，随项目采用 MIT License。

## Python 依赖

直接依赖见 `requirements.txt`，开发依赖及传递依赖见 `requirements-dev.txt` 和 `requirements-lock.txt`。第三方包不随本项目改变许可证，使用和分发时应遵守其各自条款。

主要依赖包括：

- PySide6／Qt for Python：LGPL、GPL 或商业许可路径，具体以所用组件及 Qt 官方条款为准；
- requests：Apache-2.0；
- beautifulsoup4：MIT；
- lxml：BSD 系列许可；
- openpyxl：MIT；
- websocket-client：Apache-2.0；
- pytest：MIT；
- PyInstaller：GPL 及引导程序例外条款。

以上列表用于帮助审查，不替代依赖包内的完整许可证文本。

## 二进制发布

仅公开源代码与分发包含 Qt／PySide6 等运行库的 EXE、ZIP 不是同一种分发场景。Windows 发布脚本会从实际安装环境收集锁定依赖的元数据、许可证和版权声明，并将 GNU 与 Python 固定许可材料放入 `第三方许可/`；具体文件和版本记录在该目录的 `MANIFEST.json`。

`第三方许可/README.txt` 记录 PySide6 版本、官方源码地址、动态链接与重新链接提示。发布者仍须核对实际二进制包含的组件、所选择的许可路径，以及动态链接、重新链接和源代码提供义务。附带许可材料不等于对所有发布场景作出合规保证，本说明不是法律意见。

## 船公司与网站

COSCO、MSC、CMA CGM、Maersk、Hapag-Lloyd、ZIM 及其他船公司名称、标识和商标归各自权利人所有。项目名称仅用于说明数据源和兼容对象，不表示隶属、合作或背书。

网站数据、页面结构和 API 的权利及使用条件由各服务方规定。开源许可证只覆盖本项目有权授权的代码和原创素材，不授予第三方数据、商标或服务的额外权利。

仓库不内置任何船公司网站前端使用的 subscription-key、Consumer-Key 或其他访问凭据。ZIM 与马士基相关前端键由使用者通过环境变量自行提供（马士基为可选项），这些键不属于本项目，也不表示本项目或使用者获得船公司的额外授权。使用者应自行确认访问方式符合对应网站条款。
