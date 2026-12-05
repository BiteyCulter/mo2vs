# MO2 虚拟分隔符与别名

在 Mod Organizer 2 的原生左栏创建可嵌套、折叠、重名的虚拟分隔符。拖动分组时，组内 Mod 一起移动，MO2 的真实优先级随之更新。已在 Windows 上使用 MO2 2.5.2 和 Skyrim Special Edition 验证。

## 安装与升级

1. 从 [GitHub Releases](https://github.com/BiteyCulter/mo2vs/releases) 下载 `mo2vs-1.0.0.zip`。
2. 关闭 MO2，把 ZIP 解压到 `ModOrganizer.exe` 所在目录。安装后的文件应为 `plugins/mo2_virtual_separators.py`。
3. 升级时覆盖同名文件。若手头有改名的旧版副本，请移到 `plugins` 目录之外。重新启动 MO2，在左栏右键一个 Mod，打开「虚拟分隔符与别名」。

插件使用 MO2 随附的 Python 和 PyQt6。MO2 2.5.2 的设置页会将此版本显示为 `1.0.0.0`。已有的虚拟分组会在当前配置档中继续加载。

## 常用操作

| 想做什么 | 操作 |
| --- | --- |
| 创建分组 | 左栏使用「无」分组并按优先级排序。连续选中同一层级的多个 Mod，右键新建虚拟分隔符，即可把选中项归入一组。 |
| 移动整组 | 将标题拖到另一组标题中央可嵌套，拖到边缘可放在同级。拖到组外 Mod 行中央时，往上拖放到它上方，往下拖放到它下方。 |
| 区分层级 | 右键标题，选择「设置第 N 级底色」。选中 Mod 时父组会高亮，折叠后仍可看到冲突或右栏插件来源标记。 |
| 设置别名 | 右键普通 Mod 选择「设置模组别名」。显示格式为 `别名(原名)`，文件夹继续使用原名。 |
| 导入原版分隔符 | 右键 Mod →「虚拟分隔符与别名」→「一键导入本配置档的原版分隔符」。原目录、颜色、启用状态和排序都会保留。 |

每个配置档使用各自的 `virtual-separators.json` 保存分组。导入前的布局、Mod 清单及原版分隔符元数据保存在该配置档的 `virtual-separators-backups` 目录。关闭 MO2 后，将相应备份中的 `virtual-separators.json` 复制回配置档，即可恢复导入前的布局。

## 开发验证

在可导入 `PyQt6.QtTest` 和 `PyQt6.QtDesigner` 的 Python 环境中，从项目根目录执行控件回归测试。

```powershell
python -m unittest review.test_mo2_plugin review.test_native -v
```

Windows 实机验收脚本会创建临时 MO2 副本和专用配置档，验证拖放、冲突高亮、原版分隔符迁移、重启及停用。将下方路径替换为已配置 Skyrim Special Edition 的 MO2 安装目录。

```powershell
python -B review/run_mo2_acceptance.py 'C:\path\to\ModOrganizer'
```
