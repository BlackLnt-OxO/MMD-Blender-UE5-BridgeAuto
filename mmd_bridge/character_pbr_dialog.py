"""Per-source PMX material overrides in the existing desktop application."""
import copy
from html import escape
from pathlib import Path

from PySide6 import QtWidgets as W, QtGui as G, QtCore as C

from . import realistic
from .character_pbr import (TYPES, PARAMETERS, SEMANTICS, DEFAULTS, validate_override,
                            parameter_defaults, plan, texture_files, analysis_record,
                            review_reasons, detail_map_names, SURFACE_LIBRARY, SURFACE_PARAMETERS,
                            RAIN_PARAMETERS, W5_RAIN, W5_PRESETS, WARM_SKIN_PRESETS, Y3_KNIT_PARAMETERS,
                            Y3_PRESETS, Y3_TOE, SKIN_TONE_PRESETS, surface_family)
from .core import DEFAULT_SKIN_TONE, Settings, resource_root


def _populate_previews(combo, choices, selected):
    previews = resource_root()/'resources/character_materials/Character_PBR/previews'
    combo.clear()
    for preset, label, image_name in choices:
        combo.addItem(label, preset)
        tip = escape(label)
        if image_name and (path := previews/image_name).is_file():
            image = escape(C.QUrl.fromLocalFile(str(path)).toString(C.QUrl.FullyEncoded), quote=True)
            tip = (f'<p style="margin-top:0; margin-bottom:6px"><b>{tip}</b></p>'
                   f'<p style="margin:0"><img src="{image}" width="304"></p>')
        combo.setItemData(combo.count()-1, tip, C.Qt.ToolTipRole)
    index = combo.findData(selected)
    if index >= 0:
        combo.setCurrentIndex(index)
    combo.setToolTip(combo.itemData(combo.currentIndex(), C.Qt.ToolTipRole) or '')


def populate_surface_previews(combo, family, *, inherit=False, selected=None, kind=None):
    entries = [(preset, label, image_name) for preset, (label, image_name) in SURFACE_LIBRARY.get(family, {}).items()
               if preset != W5_RAIN or selected == W5_RAIN]
    if kind in realistic.RECIPES:
        preset, label = realistic.RECIPES[kind]
        if not entries:
            entries.append(('classic','原版 PBR',None))
        entries.append((preset,label,preset+'.png'))
    if inherit:
        entries.insert(0, (None, '按任务或当前槽的材质', None))
    _populate_previews(combo, entries, selected)


def populate_skin_tone_previews(combo, *, selected=DEFAULT_SKIN_TONE, inherit=False):
    entries = [(preset, f'{label} · #{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}', image_name)
               for preset, (label, rgb, image_name) in SKIN_TONE_PRESETS.items()]
    if inherit:
        entries.insert(0, (None, '跟随角色', None))
    elif selected == '':
        entries.insert(0, ('', '沿用任务肤色', None))
    _populate_previews(combo, entries, selected)


def _preview_picker():
    combo = W.QComboBox()
    combo.currentIndexChanged.connect(lambda index: combo.setToolTip(combo.itemData(index, C.Qt.ToolTipRole) or ''))
    return combo


def surface_picker(family):
    combo = _preview_picker()
    populate_surface_previews(combo, family, selected=getattr(Settings(), f'character_{family}_material'))
    return combo


def skin_tone_picker():
    combo = _preview_picker()
    populate_skin_tone_previews(combo)
    return combo


class RealisticPicker(W.QWidget):
    """Keep the optional suite and explicit category choices independent."""
    def __init__(self):
        super().__init__()
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(0,0,0,0)
        top = W.QHBoxLayout()
        self.suite = W.QComboBox()
        self.suite.addItem('沿用现有方案',False)
        self.suite.addItem('写实材质套装',True)
        self.expand = W.QPushButton('分类与颜色')
        self.expand.setCheckable(True)
        top.addWidget(self.suite,1)
        top.addWidget(self.expand)
        layout.addLayout(top)
        panel = W.QWidget()
        fields = W.QFormLayout(panel)
        fields.setContentsMargins(0,6,0,4)
        fields.setFieldGrowthPolicy(W.QFormLayout.AllNonFixedFieldsGrow)
        self.categories = {}
        self.color = _preview_picker()
        _populate_previews(self.color, [(k,v, 'real_nylon_'+k+'.png' if k in ('black','white') else None)
                                      for k,v in realistic.COLORS.items()], 'auto')
        for kind,(preset,label) in realistic.RECIPES.items():
            combo = _preview_picker()
            _populate_previews(combo, [(None,'跟随方案',None),('original','沿用原设置',None),
                                       ('real',label,preset+'.png')],None)
            self.categories[kind] = combo
            fields.addRow({'skin':'身体皮肤','iris':'虹膜'}.get(kind,TYPES[kind]),combo)
            if kind=='hosiery':
                fields.addRow('尼龙颜色',self.color)
        layout.addWidget(panel)
        panel.hide()
        self.expand.toggled.connect(panel.setVisible)
        self.summary = W.QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        for combo in (self.suite, self.color, *self.categories.values()):
            combo.currentIndexChanged.connect(self.update_summary)
        self.update_summary()

    def value(self):
        cats = {k:w.currentData()=='real' for k,w in self.categories.items() if w.currentData()}
        if not cats and not self.suite.currentData() and self.color.currentData()=='auto':
            return {}
        return dict(version=1,suite=self.suite.currentData(),categories=cats,hosiery_color=self.color.currentData())

    def restore(self, data):
        realistic.validate(data)
        self.suite.setCurrentIndex(int(data.get('suite',False)))
        self.color.setCurrentIndex(self.color.findData(data.get('hosiery_color','auto')))
        for kind,combo in self.categories.items():
            use = data.get('categories',{}).get(kind)
            combo.setCurrentIndex(0 if use is None else 2 if use else 1)

    def update_summary(self):
        cfg = dict(character_realistic=self.value())
        names = [label for k,(_,label) in realistic.RECIPES.items() if realistic.selected(k,cfg,{})]
        self.summary.setText(' · '.join(names) if names else '可单独启用写实材质，脸部、嘴唇和头发沿用原设置。')
        self.color.setEnabled(bool(realistic.selected('hosiery',cfg,{})))
        for kind,combo in self.categories.items():
            active = bool(self.suite.currentData())
            title = realistic.RECIPES[kind][1] if active else '原设置'
            combo.setItemText(0,'跟随方案 · '+title)
            tip = combo.itemData(2 if active else 1,C.Qt.ToolTipRole)
            combo.setItemData(0,tip,C.Qt.ToolTipRole)
            combo.setToolTip(combo.itemData(combo.currentIndex(),C.Qt.ToolTipRole) or '')


class CharacterPBRDialog(W.QDialog):
    def __init__(self, snapshot, settings, parent=None, *, missing_textures=None):
        super().__init__(parent)
        self.snapshot = snapshot
        self.settings_data = copy.deepcopy(settings)
        self.custom_materials = copy.deepcopy(settings.get('character_custom_materials', {}))
        if snapshot.get('custom_mapping_snapshot'):
            self.overrides = copy.deepcopy(settings.get('character_material_overrides', {}))
            self.geometry_overrides = copy.deepcopy(settings.get('character_geometry_overrides', {}))
            self.continue_with_missing = False
            from .character_custom_dialog import CustomMappingPage
            self.custom_editor = CustomMappingPage(self, snapshot, settings)
            return
        self.files = texture_files(snapshot['model']) if Path(snapshot['model']).is_file() else []
        self.scattering = settings.get('character_skin_scattering', 'legacy_v8')
        self.overrides = copy.deepcopy(settings.get('character_material_overrides', {}))
        self.entries = self.overrides.setdefault(snapshot['sha256'], {})
        self.geometry_overrides = copy.deepcopy(settings.get('character_geometry_overrides', {}))
        self.geometry_entries = self.geometry_overrides.setdefault(snapshot['sha256'], {})
        self.current = None
        self.loading = False
        self.texture_only = settings.get('character_material_profile','character_pbr') != 'character_pbr'
        self.cel_mode = settings.get('character_material_profile') == 'builtin_cel'
        self.missing_textures = missing_textures or []
        self.continue_with_missing = False
        self.setWindowTitle('角色 · 分析材质与补选贴图' if self.texture_only or self.missing_textures else '内置PBR角色 · 分析与配置材质')
        self.resize(1120, 680 if self.texture_only else 830)
        layout = W.QVBoxLayout(self)
        from .desktop_theme import dialog_heading
        dialog_heading(layout,'材质槽与贴图','person')
        summary = W.QLabel(Path(snapshot['model']).name + ' · ' + str(len(snapshot['materials'])) +
                           ' 个材质槽 · ' + str(snapshot['texture_count']) + ' 张附带贴图')
        layout.addWidget(summary)
        if self.missing_textures:
            missing = W.QLabel('原PMX存在缺图，请选中对应槽位补选文件。\n'+'\n'.join(
                '原槽 '+str(r['pmx_index'])+' · '+r['name']+' · '+{'base_color':'基础色','sphere':'Sphere／MatCap'}.get(r['semantic'],r['semantic'])+' · '+r['reference']+' · 透明度 '+str(r['alpha'])
                for r in self.missing_textures))
            missing.setWordWrap(True);layout.addWidget(missing)
        hint = W.QLabel('黄色文字表示物理材质、资源或几何用途待确认；选中后可更改材质类型，自动沿用原贴图并匹配同名辅助图。自动透明分类在 Blender 准备时按实际 UV 计算；几何设置需新建任务重新导出。')
        hint.setWordWrap(True); layout.addWidget(hint)
        if self.texture_only:hint.setText('补选原PMX基础色与Sphere／MatCap；保持当前着色预设和原始透明度。映射仅用于转换副本。修改后请新建任务重新导出。')
        split = W.QSplitter(); layout.addWidget(split, 1)
        self.slots = W.QListWidget(); split.addWidget(self.slots)
        for index, row in enumerate(snapshot['materials']):
            self.slots.addItem('')
            self.update_slot(index, row['pbr'])
        scroll = W.QScrollArea(); scroll.setWidgetResizable(True); split.addWidget(scroll)
        content = W.QWidget(); form = W.QFormLayout(content); scroll.setWidget(content)
        self.form = form
        self.kind = W.QComboBox(); self.kind.addItem('自动识别', 'auto')
        for key, title in TYPES.items(): self.kind.addItem(title, key)
        form.addRow('物理材质类型', self.kind)
        self.surface = _preview_picker()
        self.surface.currentIndexChanged.connect(self.surface_changed)
        form.addRow('表面预设', self.surface)
        self.hosiery_color = _preview_picker()
        _populate_previews(self.hosiery_color, [(None,'跟随方案',None)]+[
            (k,v,'real_nylon_'+k+'.png' if k in ('black','white') else None)
            for k,v in realistic.COLORS.items()],None)
        self.hosiery_color.currentIndexChanged.connect(self.surface_changed)
        form.addRow('丝袜颜色',self.hosiery_color)
        self.color_sample = W.QLabel()
        self.color_sample.setWordWrap(True)
        form.addRow('采样结果', self.color_sample)
        self.skin_tone = _preview_picker()
        self.skin_tone.currentIndexChanged.connect(self.refresh_preview)
        form.addRow('肤色预设', self.skin_tone)
        self.geometry_local = W.QComboBox()
        for label, value in (('自动判断', 'auto'), ('纳入局部一级', 'include'), ('排除局部一级', 'exclude')):
            self.geometry_local.addItem(label, value)
        form.addRow('局部细分用途', self.geometry_local)
        self.geometry_host = W.QComboBox(); self.geometry_host.addItem('自动判断宿主', None)
        for row in snapshot['materials']:
            self.geometry_host.addItem(str(row['pmx_index'])+' · '+row['name'], row['pmx_index'])
        form.addRow('贴片宿主槽', self.geometry_host)
        geometry_hint = W.QLabel('几何设置用于局部一级细分，需新建任务重新导出；“应用材质到UE”不会修改网格。')
        geometry_hint.setWordWrap(True); form.addRow(geometry_hint)
        self.alpha = W.QComboBox()
        for label, key in (('自动分析', 'auto'), ('不透明', 'opaque'), ('镂空遮罩', 'masked'), ('半透明', 'translucent')):
            self.alpha.addItem(label, key)
        form.addRow('透明模式', self.alpha)
        self.matcap = W.QComboBox()
        for label, key in (('跟随原PMX', 'source_auto'), ('强制开启', 'on'), ('关闭', 'off')):
            self.matcap.addItem(label, key)
        form.addRow('MatCap', self.matcap)
        labels = {'Roughness':'粗糙度','Metallic':'金属度','Specular':'反射强度','DetailStrength':'微法线强度',
                  'DetailTiling':'细节重复','SSSStrength':'皮肤散射','Anisotropy':'各向异性',
                  'HairDirection':'头发方向（度）','MatCapStrength':'MatCap强度','ClearCoat':'清漆强度',
                  'CoatRoughness':'清漆粗糙度','Opacity':'不透明度','EmissiveStrength':'自发光强度',
                  'IrisDepth':'虹膜深度（需遮罩）','Fuzz':'布料纤维光泽',
                  'FabricDirection':'纤维高光方向（度）', 'HosieryCoverage':'丝袜织物覆盖',
                  'HosieryEdgeDensity':'丝袜侧面加密',
                  'HosieryThickness':'丝袜厚度', 'FuzzBrightness':'纤维提亮',
                  'HosieryKnitContrast':'Y3 针织清晰度', 'HosieryKnitScale':'Y3 针织尺寸',
                  'FabricRoughnessVariation':'织物粗糙度变化', 'SkinRosiness':'皮肤粉嫩度',
                  'SkinHighlightWidth':'主高光范围倍率', 'SkinHighlightSoftness':'外围高光柔和度',
                  'SkinHighlightBlend':'柔光混合比例',
                  'SSSDetailPreservation':'鼻部等细节保留', 'SSSMaskFloor':'自动散射遮罩下限',
                  'WetAmount':'水渍强度','WetTiling':'水滴重复','WetRotation':'流痕方向（度）',
                  'WetNormalStrength':'水滴凸起','WetRoughness':'湿层粗糙度','WetReflection':'UE 湿膜反射强度',
                  'FlushMask':'泛红遮罩值','FilmMask':'湿膜遮罩值','SSSScaleCm':'散射距离（cm）',
                  'RainBeads':'W5 水珠密度','RainStreaks':'W5 流痕密度','RainFilm':'W5 湿膜量','RainGlint':'W5 卡通亮纹',
                  'RainScale':'W5 水渍尺寸','RainSpeed':'W5 流速','RainTime':'W5 取样时间（秒）',
                  'RainStopAt':'W5 停雨时刻（秒）','RainStopAge':'W5 停雨经过时间（秒）'}
        self.wet = W.QCheckBox('启用水滴与流痕')
        form.addRow('皮肤水渍', self.wet)
        self.params, self.param_rows = {}, {}
        self.thickness_value = None
        self.thickness_presets = {}
        labels.update(realistic.NYLON_LABELS)
        for key, (low, high, default) in PARAMETERS.items():
            if key == 'WetEnabled': continue
            field = W.QDoubleSpinBox(); field.setRange(low, high)
            field.setDecimals(4 if key in ('IrisDepth', 'Roughness', 'WetRoughness') else 3); field.setValue(default)
            field.setSingleStep(.001 if key == 'IrisDepth' else 1 if high > 2 else .025)
            if key.startswith('SkinHighlight'):
                field.setToolTip('双层GGX高光：主范围乘以表面粗糙度；柔和度扩展外围；混合比例增大时外围占比提高。应用到UE后写入该槽独立的Subsurface Profile，UE中打开实例的覆盖配置可实时编辑。光源尺寸和角度也会影响最终范围。')
            if key in ('RainTime', 'RainStopAt', 'RainStopAge'):
                field.setSpecialValueText({'RainTime': '随引擎时间', 'RainStopAt': '持续降雨',
                                           'RainStopAge': '采用停雨时刻'}[key])
            self.params[key] = field
            row_widget = field
            if key == 'HosieryThickness':
                row_widget = W.QWidget(); thickness_layout = W.QHBoxLayout(row_widget)
                thickness_layout.setContentsMargins(0, 0, 0, 0)
                # Retain the original three shortcuts and allow continuous input on fine nylon.
                field.setParent(row_widget); field.setDecimals(6); field.setSingleStep(.05)
                thickness_layout.addWidget(field); field.hide()
                label = W.QLabel(); self.thickness_value = label
                def show_thickness(value, target=label):
                    title = next((title for title, number in (('薄', .35), ('中', 1.), ('厚', 2.5))
                                  if abs(value-number)<1e-6), '自定义')
                    target.setText(title+' · '+format(value, '.6f').rstrip('0').rstrip('.'))
                field.valueChanged.connect(show_thickness); show_thickness(default)
                thickness_layout.addWidget(label, 1)
                for title, value in (('薄', .35), ('中', 1.), ('厚', 2.5)):
                    button = W.QPushButton(title); button.setMaximumWidth(42)
                    button.clicked.connect(lambda _=False, value=value, target=field: target.setValue(value))
                    thickness_layout.addWidget(button); self.thickness_presets[title] = button
                row_widget.setToolTip('写实尼龙可输入 0–3 的连续厚度。薄、中、厚为快捷值，UE 实例对应 HosieryThickness。')
            self.param_rows[key] = row_widget
            form.addRow(labels[key], row_widget)
        self.textures = W.QTableWidget(len(SEMANTICS), 4)
        self.textures.setHorizontalHeaderLabels(['贴图用途', '文件（留空使用自动）', '通道', '反转'])
        self.texture_fields = {}
        titles = ('基础色','法线','粗糙度','金属度','AO','透明遮罩','自发光颜色','自发光遮罩','Sphere／MatCap','头发方向','虹膜遮罩','面部散射遮罩','泛红遮罩','局部湿膜遮罩')
        for index, (semantic, title) in enumerate(zip(SEMANTICS, titles)):
            self.textures.setItem(index, 0, W.QTableWidgetItem(title))
            box = W.QWidget(); line = W.QHBoxLayout(box); line.setContentsMargins(0, 0, 0, 0)
            path = W.QLineEdit(); browse = W.QPushButton('…'); browse.setMaximumWidth(28)
            line.addWidget(path); line.addWidget(browse)
            browse.clicked.connect(lambda _=False, target=path: self.browse(target))
            self.textures.setCellWidget(index, 1, box)
            vector = semantic in ('normal', 'base_color', 'sphere', 'direction', 'emission')
            channel = W.QComboBox(); channel.addItems(['rgb'] if vector else ['r', 'g', 'b', 'a'])
            self.textures.setCellWidget(index, 2, channel)
            invert = W.QCheckBox(); invert.setEnabled(not vector)
            self.textures.setCellWidget(index, 3, invert)
            self.texture_fields[semantic] = (path, channel, invert)
        self.textures.horizontalHeader().setSectionResizeMode(1, W.QHeaderView.Stretch)
        self.textures.verticalHeader().setDefaultSectionSize(46)
        self.textures.setMinimumHeight(390)
        if self.texture_only:
            self.textures.setMinimumHeight(120);self.textures.setMaximumHeight(165)
            self.textures.verticalHeader().hide()
            self.textures.setColumnHidden(2,True);self.textures.setColumnHidden(3,True)
        form.addRow(self.textures)
        self.auto_maps = W.QLabel(); self.auto_maps.setWordWrap(True)
        if self.texture_only:self.auto_maps.setSizePolicy(W.QSizePolicy.Preferred,W.QSizePolicy.Maximum)
        form.addRow('自动匹配', self.auto_maps)
        self.evidence = W.QPlainTextEdit(); self.evidence.setReadOnly(True); self.evidence.setMaximumHeight(120)
        form.addRow('来源与待确认项', self.evidence)
        split.setSizes([300, 800])
        actions = W.QHBoxLayout(); layout.addLayout(actions)
        reset = W.QPushButton('当前材质恢复自动'); reset.clicked.connect(self.reset_current); actions.addWidget(reset)
        apply = W.QPushButton('应用当前材质到UE'); apply.clicked.connect(self.apply_live); actions.addWidget(apply)
        undo = W.QPushButton('撤销上次UE材质应用'); undo.clicked.connect(self.undo_live); actions.addWidget(undo)
        if self.texture_only:
            apply.setEnabled(False);undo.setEnabled(False)
            apply.setToolTip('此入口仅用于已导入的内置PBR角色；当前预设补图后请新建任务重新导出')
        if self.missing_textures:
            keep=W.QPushButton('保留缺图诊断并继续');keep.clicked.connect(self.accept_missing);actions.addWidget(keep)
        actions.addStretch()
        buttons = W.QDialogButtonBox(W.QDialogButtonBox.Save | W.QDialogButtonBox.Cancel)
        buttons.button(W.QDialogButtonBox.Save).setText('保存映射并继续' if self.missing_textures else '保存到角色设置')
        buttons.button(W.QDialogButtonBox.Cancel).setText('取消')
        buttons.accepted.connect(self.save_and_accept); buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.slots.currentRowChanged.connect(self.select)
        self.kind.currentIndexChanged.connect(self.type_changed)
        self.geometry_local.currentIndexChanged.connect(self.geometry_changed)
        self.geometry_host.currentIndexChanged.connect(self.geometry_changed)
        self.alpha.currentIndexChanged.connect(self.refresh_preview)
        self.alpha.currentIndexChanged.connect(self.update_parameter_visibility)
        self.matcap.currentIndexChanged.connect(self.refresh_preview)
        for path, channel, invert in self.texture_fields.values():
            path.editingFinished.connect(self.refresh_preview)
            channel.currentIndexChanged.connect(self.refresh_preview)
            invert.toggled.connect(self.refresh_preview)
        first = next((i for i,r in enumerate(snapshot['materials']) if self.missing_textures and
                      r['pmx_index']==self.missing_textures[0]['pmx_index']),0)
        self.slots.setCurrentRow(first)
        if self.texture_only:
            for widget in (self.kind,self.geometry_local,self.geometry_host,geometry_hint,self.alpha,self.matcap):
                form.setRowVisible(widget,False)
            if self.cel_mode:
                form.setRowVisible(self.kind, True)
                hint.setText('按原槽确认卡通部位与基础图／Sphere；不使用PBR参数。头发优先原PMX启用的Sphere，未启用时用Cel头发MatCap。补图或改类型后请新建任务。')

    def update_slot(self, index, pbr):
        row = self.snapshot['materials'][index]; item = self.slots.item(index)
        if self.texture_only:
            reasons=list(pbr.get('issues',[]))+['缺少效果贴图：'+r['reference'] for r in pbr.get('missing_effects',[])]
            item.setText(str(row['pmx_index'])+' · '+row['name']+(' · 缺图待补选' if reasons else ''))
            item.setForeground(G.QBrush(G.QColor('#d8b45a')) if reasons else G.QBrush())
            item.setToolTip('\n'.join(reasons));return
        reasons = review_reasons(pbr)
        geometry = self.geometry_purpose(row, pbr)
        if row.get('geometry_purpose') and geometry.get('needs_review'):
            reasons += ['几何用途待确认：'+'；'.join(geometry['reasons'])]
        status = {'white': ' · 缺图白模', 'needs_review': ' · 待复核'}.get(pbr.get('status'), '')
        if pbr.get('status') == 'needs_review' and pbr.get('missing_effects'):
            status = ' · 缺效果图，待复核'
        if reasons and not status: status = ' · 待确认'
        manual = ' · 手动' if pbr.get('classification', {}).get('method') == 'manual_override' else ''
        item.setText(str(row['pmx_index'])+' · '+row['name']+'  ['+TYPES[pbr['type']]+']'+manual+status)
        item.setForeground(G.QBrush(G.QColor('#d8b45a')) if reasons else G.QBrush())
        item.setToolTip('\n'.join(reasons) if reasons else '类型已确认；可选中调整')

    def refresh_preview(self):
        if self.loading or self.current is None: return
        row = self.snapshot['materials'][self.current]
        # Blank fields remain automatic, not stored file overrides. Manual files,
        # channels and inversion survive type changes and retain priority.
        value = {'type': self.kind.currentData(), 'alpha_mode': self.alpha.currentData(),
                 'matcap_mode': self.matcap.currentData(), 'textures': {}}
        if self.surface.currentData() is not None:
            value['surface_preset'] = self.surface.currentData()
        if self.hosiery_color.currentData() is not None:
            value['hosiery_color'] = self.hosiery_color.currentData()
        if self.skin_tone.currentData() is not None:
            value['skin_tone'] = self.skin_tone.currentData()
        for semantic, (path, channel, invert) in self.texture_fields.items():
            if path.text().strip():
                value['textures'][semantic] = {'path': path.text().strip(), 'channel': channel.currentText(),
                                               'invert': invert.isChecked()}
        cfg = copy.deepcopy(self.settings_data)
        cfg['model'] = self.snapshot['model']
        cfg['character_material_overrides'] = copy.deepcopy(self.overrides)
        cfg['character_material_overrides'][self.snapshot['sha256']][str(row['pmx_index'])] = value
        pbr = plan(analysis_record(row), cfg, self.snapshot['sha256'], self.files,
                   mesh=self.snapshot.get('analysis_mesh'))
        self.preview = pbr
        info = pbr.get('realistic_analysis',{})
        self.form.setRowVisible(self.color_sample, bool(info) and not self.texture_only)
        swatch = info.get('swatch')
        route = ('不透明复合' if pbr.get('printed_hosiery') else '独立透射') if pbr.get('hosiery_color') else ''
        sample = (f'<span style="color:{swatch}">████</span> {swatch} · ' if swatch else '')
        message = info.get('reason') or (realistic.COLORS.get(pbr.get('hosiery_color'),'')+' · '+route
                                        if route else '身体槽已检查头部权重')
        self.color_sample.setText(sample+escape(message))
        self.loading = True
        for semantic, (path, channel, invert) in self.texture_fields.items():
            automatic = pbr['textures'].get(semantic, {})
            path.setPlaceholderText(automatic.get('path', '未找到明确来源'))
            path.setToolTip(path.text().strip() or automatic.get('path', '未找到明确来源'))
            if not path.text().strip():
                channel.setCurrentText(automatic.get('channel', 'rgb' if channel.count() == 1 else 'r'))
                invert.setChecked(automatic.get('invert', False))
        self.loading = False
        details = '、'.join(detail_map_names(pbr['type']).values())
        matched = '、'.join(semantic for semantic, spec in pbr['textures'].items() if spec.get('kind') == 'sidecar') or '无明确同名辅助图'
        self.auto_maps.setText('原基础色／MatCap按来源保留；同名辅助图：'+matched+'；内置细节：'+details)
        if self.texture_only:self.auto_maps.setText('保留原PMX的基础图、Sphere模式与透明度；明确手选的文件优先。')
        self.update_slot(self.current, pbr)
        self.show_evidence(row, pbr)

    def browse(self, target):
        path, _ = W.QFileDialog.getOpenFileName(self, '选择材质贴图', str(Path(self.snapshot['model']).parent),
                                               '贴图 (*.png *.jpg *.jpeg *.tga *.bmp *.exr *.tif *.tiff *.dds *.sph *.spa)')
        if path:
            target.setText(path);self.refresh_preview()

    def store(self):
        if self.current is None: return
        row = self.snapshot['materials'][self.current]
        geometry = {'local': self.geometry_local.currentData()}
        host = self.geometry_host.currentData()
        if host is not None:
            if host == row['pmx_index']:
                raise ValueError('贴片宿主不能是当前槽')
            geometry['host'] = host
        if geometry != {'local':'auto'}: self.geometry_entries[str(row['pmx_index'])] = geometry
        else: self.geometry_entries.pop(str(row['pmx_index']), None)
        value = {'type': self.kind.currentData(), 'alpha_mode': self.alpha.currentData(),
                 'matcap_mode': self.matcap.currentData(), 'params': {}, 'textures': {}}
        choice = self.surface.currentData()
        if choice is not None and self.surface.isVisibleTo(self):
            value['surface_preset'] = choice
        if self.hosiery_color.currentData() is not None and self.hosiery_color.isVisibleTo(self):
            value['hosiery_color'] = self.hosiery_color.currentData()
        tone = self.skin_tone.currentData()
        if tone is not None and self.skin_tone.isVisibleTo(self):
            value['skin_tone'] = tone
        defaults = self.surface_baseline
        if row['pbr'].get('surface_preset', 'classic') == self.effective_surface_preset() == 'classic':
            defaults = self.source_baseline
        for key, field in self.params.items():
            if abs(field.value()-defaults[key]) > 1e-6:
                value['params'][key] = field.value()
        if self.wet.isChecked() != bool(defaults.get('WetEnabled', 0)):
            value['params']['WetEnabled'] = float(self.wet.isChecked())
        previous = self.entries.get(str(row['pmx_index']), {})
        if self.texture_only:
            value=copy.deepcopy(previous)
            if self.cel_mode:
                value['type'] = self.kind.currentData()
            textures=value.setdefault('textures',{})
            for semantic in ('base_color','sphere'):
                path,channel,invert=self.texture_fields[semantic]
                if path.text().strip():textures[semantic]={'path':path.text().strip(),'channel':'rgb','invert':False}
                else:textures.pop(semantic,None)
            validate_override(value)
            self.entries[str(row['pmx_index'])]=value
            return
        # Explicit existing parameters must survive reopening and saving.
        for key in previous.get('params', {}):
            value['params'][key] = float(self.wet.isChecked()) if key == 'WetEnabled' else self.params[key].value()
        for semantic, (path, channel, invert) in self.texture_fields.items():
            if path.text().strip():
                value['textures'][semantic] = {'path': path.text().strip(), 'channel': channel.currentText(),
                                               'invert': invert.isChecked()}
        validate_override(value)
        self.entries[str(row['pmx_index'])] = value

    def select(self, index):
        if index < 0: return
        self.store()
        self.current = index; self.loading = True
        row = self.snapshot['materials'][index]; pbr = row['pbr']
        geometry = self.geometry_entries.get(str(row['pmx_index']), {})
        self.geometry_local.setCurrentIndex(self.geometry_local.findData(geometry.get('local','auto')))
        self.geometry_host.setCurrentIndex(self.geometry_host.findData(geometry.get('host')))
        for i in range(1, self.geometry_host.count()):
            self.geometry_host.model().item(i).setEnabled(self.geometry_host.itemData(i) != row['pmx_index'])
        saved = self.entries.get(str(row['pmx_index']), {})
        for field, key, default in ((self.kind, 'type', 'auto'), (self.alpha, 'alpha_mode', 'auto'),
                                    (self.matcap, 'matcap_mode', 'source_auto')):
            field.setCurrentIndex(field.findData(saved.get(key, default)))
        kind = saved.get('type', 'auto')
        family = surface_family(pbr['type'] if kind == 'auto' else kind)
        populate_surface_previews(self.surface, family, inherit=True, selected=saved.get('surface_preset'),
                                  kind=pbr['type'] if kind=='auto' else kind)
        self.hosiery_color.setCurrentIndex(max(0,self.hosiery_color.findData(saved.get('hosiery_color'))))
        populate_skin_tone_previews(self.skin_tone, inherit=True, selected=saved.get('skin_tone'))
        self.source_baseline = {key: pbr['params'].get(key, DEFAULTS[pbr['type']].get(key, default))
                                for key, (_, _, default) in PARAMETERS.items()}
        self.surface_baseline = self.source_baseline
        for key, field in self.params.items():
            default = pbr['params'].get(key, DEFAULTS[pbr['type']].get(key, PARAMETERS[key][2]))
            field.setValue(saved.get('params', {}).get(key, default))
        self.wet.setChecked(bool(saved.get('params', {}).get('WetEnabled', pbr['params'].get('WetEnabled', 0))))
        for semantic, (path, channel, invert) in self.texture_fields.items():
            binding = saved.get('textures', {}).get(semantic, {})
            automatic = pbr['textures'].get(semantic, {})
            path.setText(binding.get('path', '')); path.setPlaceholderText(automatic.get('path', '未找到明确来源'))
            channel.setCurrentText(binding.get('channel', automatic.get('channel', 'r')))
            invert.setChecked(binding.get('invert', False))
        self.loading = False
        self.refresh_preview()
        self.update_parameter_visibility()

    def show_evidence(self, row, pbr):
        if self.texture_only:
            refs=pbr.get('source_references',{})
            lines=['原PMX透明度：'+str(row.get('diffuse',[1,1,1,1])[3]),
                   '原基础图引用：'+refs.get('texture_rel_path',''),
                   '原Sphere引用：'+refs.get('sphere_texture_rel_path','')]
            lines += ['手动 '+key+'：'+value['path'] for key,value in pbr.get('textures',{}).items() if value.get('kind')=='manual']
            lines += list(pbr.get('issues',[]))
            self.evidence.setPlainText('\n'.join(lines));return
        lines = ['当前类型：'+TYPES[pbr['type']], '原PMX Sphere模式：'+str(row.get('sphere_mode', 0)),
                 '原PMX透明度：'+str(row.get('diffuse', [1, 1, 1, 1])[3])]
        evidence = pbr.get('classification', {})
        fields = {'source_name':'原材质名', 'name':'材质名称', 'mmd.name_j':'PMX原名',
                  'mmd.name_e':'PMX英文名', 'override.type':'手动指定'}
        if evidence.get('method') == 'manual_override':
            lines.append('已使用手动类型；自动初判：'+TYPES[evidence['automatic_type']])
        elif evidence.get('method') == 'uv_eye_color':
            lines.append('分类依据：实际UV区域的眼白颜色复核')
        elif evidence.get('field'):
            lines.append('分类依据：'+fields.get(evidence['field'], evidence['field'])+'「'+evidence.get('matched', '')+'」')
            lines.append('命中规则：名称关键词→'+TYPES[evidence['type']])
            if evidence['type']=='generic':lines.append('具体物理材质不足以确定，保留通用PBR并待复核')
        elif evidence:
            lines.append('名称不足以确定材质，使用通用PBR并待复核')
        if evidence.get('conflicts'):
            lines.append('其他类型命中：'+'；'.join(fields.get(item['field'], item['field'])+'→'+TYPES[item['type']]
                                               +'「'+item.get('matched','')+'」'
                                               for item in evidence['conflicts'][:4]))
        face_source = pbr.get('face_parameter_source')
        if face_source:
            lines.append('嘴唇：导入时继承面部槽 '+str(face_source['pmx_index'])+'「'+face_source['name']+'」参数；保留唇色与手动覆盖')
        elif pbr.get('surface_role') == 'lips':
            lines.append('嘴唇使用面部材质；面部参数来源待复核')
        info = pbr.get('realistic_analysis',{})
        if 'swatch' in info:
            route = '不透明复合' if pbr.get('printed_hosiery') else '独立透射' if pbr.get('hosiery_color') else '保留原样'
            lines.append(f"基础色 {info['swatch']} · {info['samples']} 个样本 · 腿部权重 {info['leg_weight_ratio']:.0%} · 底层匹配 {info['backing']:.0%}")
            lines.append(route+' · '+realistic.COLORS.get(pbr.get('hosiery_color'),'待复核'))
        lines += review_reasons(pbr)
        geometry=self.geometry_purpose(row,pbr)
        role_names={'body':'身体','face':'面部／嘴唇','neck':'颈部','close_fitting':'贴身软层','legwear':'贴腿软层','attached_layer':'附属贴层','excluded':'排除','unknown':'待确认'}
        lines += ['几何用途：'+role_names[geometry['role']]+' · '+('纳入局部组' if geometry['local_selected'] else '不自动纳入'),
                  '几何依据：'+'；'.join(geometry['reasons'])]
        if geometry.get('host_override') is not None: lines.append('用户指定贴片宿主：'+str(geometry['host_override']))
        lines += [str(x['reason'])+' · '+'; '.join(x.get('paths', [])) for x in pbr['candidates']]
        self.evidence.setPlainText('\n'.join(lines))

    def geometry_purpose(self, row, pbr):
        from .character_geometry_roles import purpose
        record=analysis_record(row);record['character_material']={'pbr':pbr}
        return purpose(record,row.get('geometry_purpose',{}).get('evidence',{}),
                       self.geometry_entries.get(str(row['pmx_index']),{}),
                       extended=bool(self.settings_data.get('character_geometry_mode')))

    def geometry_changed(self):
        if self.loading or self.current is None:return
        self.store();self.refresh_preview()

    def effective_surface_preset(self):
        choice = self.surface.currentData()
        if choice is not None:
            return choice
        pbr = self.snapshot['materials'][self.current]['pbr']
        kind = pbr['type'] if self.kind.currentData() == 'auto' else self.kind.currentData()
        family = surface_family(kind)
        if family == 'skin' and pbr.get('surface_role') == 'lips' and pbr.get('face_parameter_source'):
            return pbr.get('surface_preset', 'classic')
        return realistic.selected(kind,self.settings_data,{}) or self.settings_data.get(f'character_{family}_material', 'classic')

    def type_changed(self):
        if self.loading or self.current is None: return
        kind = self.kind.currentData()
        if kind == 'auto': kind = self.snapshot['materials'][self.current]['pbr']['type']
        self.loading = True
        populate_surface_previews(self.surface, surface_family(kind), inherit=True, kind=kind)
        self.loading = False
        self.surface_changed(reset=True)
        self.wet.setChecked(False)
        self.refresh_preview()
        self.update_parameter_visibility()

    def surface_changed(self, _=None, *, reset=False):
        if self.loading or self.current is None:
            return
        row = self.snapshot['materials'][self.current]
        kind = self.kind.currentData()
        if kind == 'auto':
            kind = row['pbr']['type']
        defaults = parameter_defaults(kind, self.scattering, self.effective_surface_preset())
        if self.effective_surface_preset()==realistic.NYLON:
            color = self.hosiery_color.currentData() or self.settings_data.get('character_realistic',{}).get('hosiery_color','auto')
            if color=='auto':
                color = row['pbr'].get('realistic_analysis',{}).get('color')
            if color=='white':
                defaults.update(realistic.WHITE)
        previous = self.surface_baseline
        explicit = self.entries.get(str(row['pmx_index']), {}).get('params', {})
        self.loading = True
        for key, (_, _, default) in PARAMETERS.items():
            if key in ('Opacity', 'WetEnabled'):
                continue
            unchanged = key not in explicit and abs(self.params[key].value()-previous[key]) < .00051
            if reset or unchanged:
                self.params[key].setValue(defaults.get(key, default))
        self.surface_baseline = {key: defaults.get(key, default) for key, (_, _, default) in PARAMETERS.items()}
        self.surface_baseline['Opacity'] = previous['Opacity']
        self.loading = False
        self.refresh_preview()
        self.update_parameter_visibility()

    def update_parameter_visibility(self):
        if self.texture_only:
            self.form.setRowVisible(self.hosiery_color, False)
            self.form.setRowVisible(self.surface, False)
            self.form.setRowVisible(self.skin_tone, False)
            for field in self.param_rows.values():self.form.setRowVisible(field,False)
            self.form.setRowVisible(self.wet,False)
            for i,semantic in enumerate(SEMANTICS):self.textures.setRowHidden(i,semantic not in ('base_color','sphere'))
            return
        kind = self.kind.currentData()
        if kind == 'auto': kind = self.snapshot['materials'][self.current]['pbr']['type']
        family = surface_family(kind)
        preset = self.effective_surface_preset()
        warm = preset in WARM_SKIN_PRESETS
        self.form.setRowVisible(self.surface, family is not None or kind in realistic.RECIPES)
        self.form.setRowVisible(self.hosiery_color, preset == realistic.NYLON)
        self.params['HosieryThickness'].setVisible(preset == realistic.NYLON)
        self.form.setRowVisible(self.skin_tone, family == 'skin')
        specialized = {'SSSStrength': ('skin','face'), 'SSSDetailPreservation': ('face',), 'SSSMaskFloor': ('face',), 'Anisotropy': ('hair','satin','hosiery'),
                       'HairDirection': ('hair',), 'IrisDepth': ('iris',), 'Fuzz': ('cloth',),
                       'FabricDirection': ('satin','hosiery'), 'FuzzBrightness': ('cloth',),
                       'FabricRoughnessVariation': ('cloth','satin','hosiery'), 'SkinRosiness': ('skin','face'),
                       'SkinHighlightWidth': ('skin','face'), 'SkinHighlightSoftness': ('skin','face'),
                       'SkinHighlightBlend': ('skin','face'),
                       'ClearCoat': ('iris','sclera','eye_highlight','plastic','glass','teeth'),
                       'CoatRoughness': ('iris','sclera','eye_highlight','plastic','glass','teeth')}
        for key, kinds in specialized.items():
            self.form.setRowVisible(self.param_rows[key], kind in kinds)
        if preset in ('real_metal','real_leather','real_skin'):
            self.form.setRowVisible(self.param_rows['FabricRoughnessVariation'], True)
        for key in ('HosieryCoverage', 'HosieryEdgeDensity', 'HosieryThickness'):
            self.form.setRowVisible(self.param_rows[key], kind == 'hosiery' and preset != Y3_TOE)
        alpha = self.alpha.currentData()
        if alpha == 'auto': alpha = self.snapshot['materials'][self.current]['pbr'].get('alpha_mode', 'opaque')
        for key in ('SkinHighlightWidth', 'SkinHighlightSoftness', 'SkinHighlightBlend'):
            self.form.setRowVisible(self.param_rows[key], kind in ('skin','face') and alpha != 'translucent' and not warm)
        self.form.setRowVisible(self.param_rows['SkinRosiness'], kind in ('skin','face') and not warm)
        self.form.setRowVisible(self.wet, kind in ('skin', 'face') and not warm)
        for key, field in self.params.items():
            if key.startswith('Wet'):
                self.form.setRowVisible(field, kind in ('skin', 'face') and (not warm or key in ('WetAmount', 'WetRoughness')))
        for key in SURFACE_PARAMETERS:
            visible = (preset == realistic.NYLON if key in realistic.NYLON_CONTROLS else
                       preset == realistic.NYLON or preset in Y3_PRESETS if key in Y3_KNIT_PARAMETERS else
                       preset in W5_PRESETS if key in RAIN_PARAMETERS else warm)
            self.form.setRowVisible(self.param_rows[key], visible)
        for semantic in ('skin_flush_mask', 'skin_film_mask'):
            self.textures.setRowHidden(SEMANTICS.index(semantic), not warm)
        for semantic, kinds in (('direction', ('hair',)), ('iris_mask', ('iris',)), ('sss_mask', ('face',))):
            self.textures.setRowHidden(SEMANTICS.index(semantic), kind not in kinds)

    def reset_current(self):
        index = self.current
        if index is None: return
        self.entries.pop(str(self.snapshot['materials'][index]['pmx_index']), None)
        self.current = None; self.select(index)

    def save_and_accept(self):
        self.store()
        if self.missing_textures:
            from .character_texture_review import missing_sources
            cfg=dict(self.settings_data,character_material_overrides=self.overrides)
            if missing_sources(self.snapshot['model'],cfg):
                W.QMessageBox.warning(self,'贴图仍缺失','请补选有效贴图，或明确选择“保留缺图诊断并继续”。')
                return
        self.accept()

    def accept_missing(self):
        self.store();self.continue_with_missing=True;self.accept()

    def apply_live(self):
        self.store()
        parent = self.parent()
        settings = parent.settings()
        settings.character_material_overrides = self.overrides
        row = self.snapshot['materials'][self.current]
        self.refresh_preview()
        payload = {'model': self.snapshot['model'], 'model_sha256': self.snapshot['sha256'],
                   'realistic_analysis': copy.deepcopy(self.preview.get('realistic_analysis',{})),
                   'pmx_index': row['pmx_index'], 'settings': {
                       'character_material_overrides': copy.deepcopy(self.overrides),
                       'character_pbr_options': copy.deepcopy(settings.character_pbr_options),
                       'character_skin_color_version': settings.character_skin_color_version}}
        if settings.character_realistic:
            payload['settings']['character_realistic'] = copy.deepcopy(settings.character_realistic)
        parent.execute(lambda: parent.controller.material_surface_command('character_pbr_apply',
                       project=settings.project, **payload),
                       lambda result: parent.log.appendPlainText('角色材质已应用：'+str(result['count'])+' 个槽；可撤销。'))

    def undo_live(self):
        parent = self.parent()
        project = parent.settings().project
        parent.execute(lambda: parent.controller.material_surface_command('character_pbr_undo',
                       project=project),
                       lambda result: parent.log.appendPlainText('角色材质已撤销：'+str(result['count'])+' 个槽。'))
