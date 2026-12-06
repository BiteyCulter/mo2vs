# MO2 虚拟分隔符与别名 · Virtual Separators and Aliases

[简体中文](#简体中文) · [English](#english) · [下载 / Download v1.4.2][zip] · [发行说明 / Release notes][release]

## 简体中文

在 Mod Organizer 2 的原生左栏，用虚拟分隔符组织 Mod。分隔符可以嵌套、折叠、留空或重名。拖动整组跨过其他 Mod 会更新真实优先级，组内顺序保持一致。已在 Windows、MO2 2.5.2 和 Skyrim Special Edition 上验证。

### 安装或升级

1. 下载 [`mo2vs-1.4.2.zip`][zip]，关闭 MO2，将 ZIP 解压到 `ModOrganizer.exe` 所在目录。插件使用 MO2 自带的 Python 和 PyQt6。
2. 确认文件位于 `plugins/mo2_virtual_separators.py`。升级时覆盖同名文件，将改过名字的旧副本移出 `plugins`，然后启动 MO2。已有配置档会继续加载原有分组。
3. 点击 **工具 → 工具插件 → 虚拟分隔符与别名** 打开插件设置。

### 使用左栏

| 操作 | 做法 |
| --- | --- |
| 新建分组 | 将左栏分组设为「无」，按优先级排序。连续选中同一级的 Mod，右键 **所有模组 → 新建虚拟分隔符…**。单选一个 Mod 时，从该项起直到下一个同级分隔符之前的连续 Mod 会一起归入新组。 |
| 移动或嵌套 | 把组标题拖到另一个标题中央可嵌套，拖到上下边缘可插入同级。拖到组外 Mod 行中央时，向上拖放到该行上方，向下拖放到下方。 |
| 发送到分隔符（1.4.2 起） | 选中一个或多个 Mod，右键 **发送到… → 分隔符…**。按名称或完整路径筛选目标，折叠组和空组也可以选择。同一父组下的重名分隔符用序号区分。确认后，所选 Mod 按原顺序移至目标组末尾。已有原版分隔符也可作为目标。 |
| 发送后的定位（1.4.3 起） | 在插件设置的 **发送行为** 中选择 **保持当前位置**（默认）、**定位到发送的 Mod** 或 **定位到目标分隔符**，点击「确定」保存。多选时，Mod 模式定位到当前显示顺序中的第一个可见成员。标题模式会展开上级并选中目标标题，目标自身保留原折叠状态。筛选隐藏目标时，左栏保留原位置。 |
| 设置别名 | 单选普通 Mod，按 **Shift+F2**，或在右键一级菜单的「重命名模组」下方选「设置模组别名…」。显示格式为 `别名(原名)`，文件夹保留原名。**F2** 仍可原生重命名。 |
| 展开与折叠（1.4.0 起） | 右键分隔符可「展开所有」「折叠所有」或「折叠其他」。折叠其他会打开当前组及其上级，保留当前组内部原有的展开状态。Shift+点击箭头可递归切换当前分支，Shift+← / Shift+→ 可分别折叠或展开整个分支。 |
| 折叠本级 / 展开本级（1.4.1 起） | 右键第二级或更深的分隔符。只要同一父组下还有分隔符展开，菜单就显示「折叠本级」；全部收起时显示「展开本级」。例如在 `1 → a` 上操作，只切换 1 的直接子分隔符 a、b、c，保留孙组和 2 下各组的状态。顶层没有此项。 |
| 搜索别名（1.4.0 起） | 直接在左栏已有的筛选框输入别名、部分别名或原名。例：`Smart Talk` 的别名是「智能对话」时，输入 `智能` 或 `对话 Talk` 均可命中。也可与 MO2 的启用状态等筛选条件叠加。 |
| 移除分隔符 | 右键标题选「移除分隔符」，或按 **Delete**。默认的「保留内容」会按原顺序将直接子项提升一级。**Esc** 可取消。 |

**「卸载组内 Mod」会从磁盘删除整个子树中可卸载的 Mod，包括已停用项，并影响所有共用该 `mods` 目录的配置档。** 确认框的详情列出将卸载和保留的条目。

左栏右键菜单会高亮指针下的可用命令。分隔符默认展开。每次手动折叠或展开后，插件会按唯一 ID 将状态写入当前配置档的 `virtual-separators-view.ini`。同名分隔符可分别恢复。文字搜索期间会临时展开匹配路径；清空搜索后恢复手动状态。

### 配色与高亮

在配色设置中可分别编辑「层级底色」和「彩虹高亮」。彩虹默认关闭。开启后，虚拟和原版分隔符会持续着色；悬停或选中时颜色加强，指向标题不会误亮下方第一个 Mod。折叠后仍能看到成员冲突或右栏插件来源的标记。

- **横向**按同一父组下的分隔符顺序轮色，普通 Mod 不占色位。
- **纵向**按嵌套深度轮色，同级同色。
- **横纵同时**每经过一个同级分隔符或进入一层子组，色序都推进一格。折叠、筛选和倒序查看都会保留色位。

可以增删、编辑和排列颜色。「导出方案」将当前草稿保存为 UTF-8 JSON；「导入方案」先预览，再点「确定」应用到同一 MO2 实例的所有配置档。v2 方案包含层级底色、高亮开关、排列方式和色序；旧版 v1 方案只更新层级底色。

### 原版分隔符与备份

原版分隔符可以继续使用。要迁移当前配置档，右键 Mod → **所有模组 → 一键导入本配置档的原版分隔符**。导入保留原目录、颜色、启用状态和真实优先级。使用优先级排序时，导入按当前升序或降序划分成员，筛选隐藏的成员也会包含在内。

每个配置档的分组保存在 `virtual-separators.json`。导入前，插件在当前配置档的 `virtual-separators-backups` 下备份布局、已有的 `modlist.txt` 和分隔符元数据。要恢复导入前的分组，关闭 MO2，把相应备份中的 `virtual-separators.json` 复制回该配置档。

## English

Organize mods in Mod Organizer 2’s native left pane with virtual separators. Groups can be nested, collapsed, empty, or share a name. Dragging a group past other mods changes the actual MO2 priorities and preserves the order within the group. Tested on Windows with MO2 2.5.2 and Skyrim Special Edition.

### Install or upgrade

1. Download [`mo2vs-1.4.2.zip`][zip], close MO2, and extract the ZIP beside `ModOrganizer.exe`. The plugin uses the Python and PyQt6 bundled with MO2.
2. Check that the installed file is `plugins/mo2_virtual_separators.py`. To upgrade, replace that file, move any renamed older copies out of `plugins`, and restart MO2. Existing profiles keep their layouts.
3. Choose **Tools → Tool Plugins → 虚拟分隔符与别名** to open the plugin settings. The plugin’s commands are labeled in Chinese.

### Use the left pane

| Task | How |
| --- | --- |
| Create a group | Turn off left-pane grouping and sort by priority. Select consecutive mods at the same level, then right-click **All Mods → 新建虚拟分隔符…**. Selecting a single mod groups it with the following mods up to the next separator at that level. |
| Move or nest | Drop a heading on the center of another heading to nest it, or on its upper or lower edge to place it at the same level. Drop on the center of a mod outside the group to land above it when dragging up or below it when dragging down. |
| Send to a separator (1.4.2+) | Select one or more mods and right-click **Send to… → Separator…**. Search by name or full path. The picker includes collapsed groups, empty groups and native separators. Numbers distinguish siblings with the same name. Confirm to move the selected mods to the end of the destination in their original order. |
| After sending (1.4.3+) | In plugin settings, open **发送行为** and choose **保持当前位置** (keep your place, default), **定位到发送的 Mod** (jump to the moved mods), or **定位到目标分隔符** (jump to the destination heading). Click **确定** to save. A multi-mod jump brings the first visible moved mod in display order into view. Jumping to a heading opens its ancestors and preserves its own fold state. If filters hide the target, the list keeps its place. |
| Set an alias | Select one ordinary mod and press **Shift+F2**, or choose **设置模组别名…** directly below **Rename Mod…** in the context menu. The label becomes `Alias(Original Name)`; the folder keeps its original name. **F2** still performs a native rename. |
| Expand and collapse (1.4.0+) | Right-click a heading for **展开所有** (expand all), **折叠所有** (collapse all), or **折叠其他** (collapse others). Collapse others opens the target and its ancestors and keeps the fold choices within that branch. Shift-click its arrow to toggle a whole branch, or use Shift+Left / Shift+Right to collapse / expand it recursively. |
| Collapse / expand siblings (1.4.1+) | Right-click a nested heading. **折叠本级** collapses all direct sibling headings, including the one you clicked. Once all are closed, the same entry becomes **展开本级**. For example, on `1 → a` it affects a, b and c under 1. Deeper fold choices and the branches under 2 are preserved. This entry is omitted at the top level. |
| Find mods by alias (1.4.0+) | Type all or part of an alias in the existing left-pane filter. For example, a mod named `Smart Talk` with the alias `Dialogue Helper` matches `helper` and `dialogue talk`. Native name searches and criteria such as Active also work. |
| Remove a separator | Right-click its heading and choose **移除分隔符**, or press **Delete**. The default, **保留内容** (keep contents), promotes direct children by one level in their existing order. Press **Esc** to cancel. |

**卸载组内 Mod (uninstall group mods) deletes eligible mods in the entire subtree from disk, including disabled mods. This affects every profile sharing that `mods` directory.** Expand the confirmation details to see which items will be removed or kept.

Left-pane context menus highlight the enabled command under the pointer. New groups start expanded. Manual fold changes are saved immediately by group ID in the profile’s `virtual-separators-view.ini` and restored across launches, including for groups with identical names. Text searches temporarily reveal matching branches; clearing the query restores the manual fold choices.

### Colors and highlights

The settings window has tabs for level backgrounds (**层级底色**) and rainbow highlights (**彩虹高亮**). Rainbow mode starts off. When enabled, virtual and native separators stay colored, with stronger emphasis on hover or selection. Hovering a heading leaves the first mod below it in its normal state. Collapsed headings can still show conflict and plugin-origin markers.

- **Horizontal** cycles through sibling separators. Ordinary mods do not consume a color.
- **Vertical** cycles by nesting depth. All separators at one depth share a color.
- **Combined** advances one color for each sibling step or nesting level. Folding, filtering, and reversing the view preserve color assignments.

Add, edit, remove, or reorder colors. **导出方案** exports the current draft as UTF-8 JSON. **导入方案** previews a file; click **确定** to apply it across the MO2 instance. A v2 palette includes level colors, the highlight switch, direction, and color sequence. Importing a v1 palette changes only the level colors.

### Native separators and backups

You can keep using native separators or import them for the current profile through **All Mods → 一键导入本配置档的原版分隔符**. Import preserves directories, colors, enabled states, and actual priorities. In priority view, group membership follows the active ascending or descending direction and includes mods hidden by filters.

Each profile stores its layout in `virtual-separators.json`. Before import, the plugin backs up the layout, the existing `modlist.txt`, and separator metadata under that profile’s `virtual-separators-backups` directory. To restore the pre-import grouping, close MO2 and copy the backed-up `virtual-separators.json` back into the profile.

## 配色示例 / Example palette

```json
{
  "format": "mo2vs.palette",
  "version": 2,
  "levels": { "1": "#405674", "2": "#365e54" },
  "highlight": {
    "enabled": true,
    "mode": "both",
    "colors": ["#ad474b", "#498463", "#486caa"]
  }
}
```

## 开发验证 / Development checks

在项目根目录运行。控件测试需要可导入 `PyQt6.QtTest` 和 `PyQt6.QtDesigner` 的 Python 环境。实机脚本会创建临时 MO2 副本及独立配置档，请将示例路径换成已配置 Skyrim Special Edition 的 MO2 安装目录。

Run from the repository root. The widget tests require a Python environment with `PyQt6.QtTest` and `PyQt6.QtDesigner`. The Windows acceptance script creates a temporary MO2 installation and isolated profiles. Replace the example path with an MO2 installation configured for Skyrim Special Edition.

```powershell
python -m unittest review.test_mo2_plugin review.test_native -v
python -B review/run_mo2_acceptance.py 'C:\path\to\ModOrganizer'
```

[zip]: https://github.com/BiteyCulter/mo2vs/releases/download/v1.4.2/mo2vs-1.4.2.zip
[release]: https://github.com/BiteyCulter/mo2vs/releases/tag/v1.4.2
