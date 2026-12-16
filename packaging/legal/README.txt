船期跟踪台 —— 第三方许可材料说明
========================================

1. 本项目的原创代码与原创界面素材采用 MIT License，完整文本见发布包根目录的 LICENSE。
   第三方软件、Qt/PySide6、Python 和各依赖包仍分别遵循其原有许可证，不随本项目改为 MIT。

2. 本包使用的 PySide6 版本为 6.11.2。其安装包元数据列出的许可路径为：
   LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only。
   本目录附有 GNU LGPL 3.0、GPL 3.0、GPL 2.0 原文，以及所用 Python 基座的 PSF 许可证。
   实际各组件的许可和版权信息仍以 packages/ 下对应安装包的元数据与许可文件为准。

   Qt for Python 官方源码仓库：
   https://code.qt.io/cgit/pyside/pyside-setup.git/
   Qt 官方许可说明：
   https://www.qt.io/licensing/

3. 动态链接与重新链接说明：
   Windows 发布包保留 Qt 的动态链接库（Qt6*.dll）及 PySide6/Shiboken 扩展文件，
   没有把这些库静态合并进一个不可拆分的应用程序文件。应用程序的 Python 源码在
   发布包的“源码”目录。需要修改或替换兼容的 Qt/PySide6 库时，可基于随附源码和
   requirements-lock.txt 重建；替换库时必须保持目录结构和接口兼容，并自行重新测试。
   本说明不应被解释为限制适用开源许可证所允许的修改、替换或逆向工程权利。

4. GNU 许可证原文的官方来源：
   LGPL-3.0.txt  https://www.gnu.org/licenses/lgpl-3.0.txt
   GPL-3.0.txt   https://www.gnu.org/licenses/gpl-3.0.txt
   GPL-2.0.txt   https://www.gnu.org/licenses/old-licenses/gpl-2.0.txt

5. 收集方式：
   打包脚本调用 packaging/collect_licenses.py，从实际安装的锁定依赖中复制 METADATA、
   LICENSE/LICENCE/COPYING/NOTICE 等文件，并生成 MANIFEST.json。Python-PSF-LICENSE.txt
   会从构建所用 Python 基座刷新。清单不包含构建机器的绝对路径。

   packages/ 包含构建和测试依赖的许可材料，因此可能多于最终程序实际加载的库；
   多列出材料不表示每个工具或开发依赖都随 EXE 被加载。

本材料用于帮助审查和履行许可义务，不是法律意见，也不构成对任何具体发布方式
已经完全满足第三方许可义务的保证。公开发布前仍应核对实际包含的组件及适用条款。
