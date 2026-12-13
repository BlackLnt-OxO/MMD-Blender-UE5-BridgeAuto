import pytest

from mmd_bridge.character_pbr import (SKIN_TONE_PRESETS, W5_DRY, W5_RAIN, Y3_SHEER, Y3_TOE, base_color_tint, inherit_lip_face_defaults,
                                      plan, validate_settings)
from mmd_bridge.core import DEFAULT_SKIN_TONE, Settings


def material(kind, index=0, alpha='opaque'):
    return {'id': str(index), 'name': kind, 'pmx_index': index,
            'mmd': {'name_e': kind, 'diffuse_alpha': 1.}, 'textures': {},
            'character_material': {'alpha_mode': alpha}}


def test_warm_wet_is_opt_in_and_slot_choice_has_priority():
    row = material('skin')
    classic = plan(row, {}, 'model')
    config = {'character_skin_material': 'skin_warm_wet'}
    warm = plan(row, config, 'model')
    assert 'surface_preset' not in classic and 'FilmMask' not in classic['params']
    assert warm['params']['Roughness'] == .4275
    assert warm['params']['SSSScaleCm'] == .38
    assert warm['params']['FilmMask'] == warm['params']['FlushMask'] == 0
    assert warm['surface_recipe_version'] == 2 and warm['params']['WetReflection'] == 1.
    assert 'WetReflection' not in classic['params']
    assert warm['signature'] != classic['signature']
    config['character_material_overrides'] = {'model': {'0': {'params': {'WetReflection': 2.}}}}
    tuned = plan(row, config, 'model')
    assert tuned['params']['WetReflection'] == 2.
    assert tuned['params']['FilmMask'] == warm['params']['FilmMask']
    assert tuned['signature'] != warm['signature']
    config['character_material_overrides'] = {'model': {'0': {'surface_preset': 'classic'}}}
    assert plan(row, config, 'model') == classic


def test_y3_preserves_source_opaque_and_hidden_semantics():
    config = {'character_hosiery_material': Y3_SHEER}
    row = material('hosiery')
    y3 = plan(row, config, 'model')
    assert y3['surface_preset'] == Y3_SHEER
    assert y3['status'] == 'needs_review' and y3['alpha_mode'] == 'opaque'
    row['character_material']['alpha_mode'] = 'translucent'
    sheer = plan(row, config, 'model')
    assert sheer['status'] == 'ready' and sheer['surface_recipe_version'] == 4
    assert sheer['params']['HosieryCoverage'] == .56
    assert sheer['params']['HosieryEdgeDensity'] == .82
    assert sheer['params']['HosieryKnitScale'] < 1.65
    classic = plan(row, {}, 'model')
    assert classic['params']['HosieryCoverage'] == .5
    assert 'HosieryKnitContrast' not in classic['params']
    config['character_material_overrides'] = {'model': {'0': {'params': {'HosieryCoverage': .4}}}}
    assert plan(row, config, 'model')['params']['HosieryCoverage'] == .4
    row['mmd']['diffuse_alpha'] = 0.
    hidden = plan(row, config, 'model')
    assert hidden['alpha_mode'] == 'masked' and hidden['params']['Opacity'] == 0.


def test_y3_reinforced_toe_can_share_a_model_with_sheer_legs():
    legs = material('hosiery', alpha='translucent')
    toe = material('hosiery', index=1)
    overrides = {'model': {'1': {'surface_preset': Y3_TOE, 'params': {'HosieryKnitScale': 1.2}}}}
    validate_settings({}, overrides)
    config = {'character_hosiery_material': Y3_SHEER, 'character_material_overrides': overrides}
    main = plan(legs, config, 'model')
    tip = plan(toe, config, 'model')
    assert main['alpha_mode'] == 'translucent' and main['surface_preset'] == Y3_SHEER
    assert tip['alpha_mode'] == 'opaque' and tip['surface_preset'] == Y3_TOE and tip['status'] == 'ready'
    assert tip['surface_recipe_version'] == 1 and tip['params']['HosieryKnitScale'] == 1.2
    assert tip['params']['Roughness'] > main['params']['Roughness']
    assert plan(toe, config, 'other_model')['surface_preset'] == Y3_SHEER
    toe['mmd']['diffuse_alpha'] = 0.
    assert plan(toe, config, 'model')['alpha_mode'] == 'masked'


def test_w5_has_local_rain_controls_and_preserves_the_skin_mask(tmp_path):
    record = material('skin', alpha='masked')
    mask = tmp_path / 'artist-shelter-mask.png'
    mask.write_bytes(b'sample texture identity')
    config = {'character_skin_material': W5_RAIN, 'character_material_overrides': {'model': {
        '0': {'params': {'RainStopAt': 3., 'RainScale': 1.4, 'Roughness': .63},
              'textures': {'skin_film_mask': {'path': str(mask), 'channel': 'g'}}},
    }}}
    rain = plan(record, config, 'model')
    assert rain['surface_preset'] == W5_RAIN and rain['surface_recipe_version'] == 2
    assert rain['status'] == 'ready' and rain['alpha_mode'] == 'masked'
    assert rain['params']['RainTime'] == rain['params']['RainStopAge'] == -1.
    assert rain['params']['FilmMask'] == 1.
    assert rain['params']['WetAmount'] == .88 and rain['params']['WetRoughness'] == .098
    assert rain['params']['Roughness'] == .63
    assert rain['params']['RainStopAt'] == 3. and rain['params']['RainScale'] == 1.4
    assert rain['textures']['skin_film_mask']['channel'] == 'g'
    for kind, style in (('skin', 'classic'), ('skin', 'skin_warm_wet'), ('hosiery', W5_RAIN)):
        other = plan(material(kind), {'character_skin_material': style}, 'model')
        assert all(not key.startswith('Rain') for key in other['params'])


def test_w5_dry_skin_tone_keeps_saved_recipes_and_manual_textures():
    def linear_rgb(color):
        return tuple(((channel / 255 + .055) / 1.055) ** 2.4 for channel in color)

    record = material('skin')
    record['mmd']['diffuse_color'] = linear_rgb((212, 154, 145))
    pbr = plan(record, vars(Settings()), 'model')
    record['character_material']['pbr'] = pbr
    expected = {'Roughness': .56, 'Specular': .245, 'SSSStrength': .135,
                'SSSScaleCm': .17, 'DetailStrength': .038}
    assert {key: pbr['params'][key] for key in expected} == expected
    assert pbr['surface_recipe_version'] == 4
    assert base_color_tint(record) == pytest.approx(linear_rgb((221, 172, 149)))
    assert base_color_tint(record, white=True) == record['mmd']['diffuse_color']
    pbr.pop('skin_tone')
    pbr.pop('role_skin_tone')
    pbr['surface_recipe_version'] = 1
    assert base_color_tint(record) == record['mmd']['diffuse_color']
    pbr['surface_recipe_version'] = 2
    assert base_color_tint(record) == pytest.approx(linear_rgb((220, 164, 120)))
    config = vars(Settings(character_skin_tone=''))
    config['character_material_overrides'] = {'model': {'0': {'params': {'Roughness': .62}}}}
    edited = plan(record, config, 'model')
    assert edited['surface_recipe_version'] == 2
    assert edited['params']['Roughness'] == .62
    record['character_material']['pbr'] = edited
    assert base_color_tint(record) == pytest.approx(linear_rgb((220, 164, 120)))
    record['character_material']['pbr'] = plan(record, {'character_skin_material': W5_RAIN}, 'model')
    assert base_color_tint(record) == pytest.approx(linear_rgb((220, 164, 120)))
    pbr['surface_recipe_version'] = 3
    record['character_material']['pbr'] = pbr
    record['textures']['base_color'] = {'path': 'skin.png'}
    pbr['textures']['base_color'] = {'kind': 'pmx'}
    gains = tuple(target / source for target, source in zip(linear_rgb((221, 172, 149)),
                                                            record['mmd']['diffuse_color'], strict=True))
    assert base_color_tint(record) == pytest.approx(gains)
    pbr['textures']['base_color']['kind'] = 'manual'
    assert base_color_tint(record) == (1., 1., 1.)


def test_new_jobs_choose_w5_dry_but_explicit_rain_and_legacy_jobs_keep_their_presets():
    settings = Settings()
    assert settings.character_skin_material == W5_DRY
    row = material('skin')
    fresh = plan(row, vars(settings), 'model')
    assert fresh['surface_preset'] == W5_DRY and fresh['params']['WetAmount'] == 0.
    assert fresh['params']['Roughness'] == .56
    restored = plan(row, {'character_skin_material': W5_RAIN}, 'model')
    assert restored['surface_preset'] == W5_RAIN and restored['params']['WetAmount'] == .88
    assert 'surface_preset' not in plan(row, {}, 'model')
    for earlier in ('classic', 'skin_warm_wet'):
        changed = plan(row, {'character_skin_material': earlier}, 'model')
        assert changed.get('surface_preset', 'classic') == earlier


@pytest.mark.parametrize('preset', ['classic', 'skin_warm_wet'])
def test_matching_the_approved_skin_color_only_updates_new_defaults(preset):
    record = material('skin')
    record['mmd']['diffuse_color'] = (.66, .32, .28)
    config = dict(vars(Settings()), character_skin_material=preset)
    legacy_config = dict(config, character_skin_color_version=0, character_skin_tone='')
    legacy = plan(record, legacy_config, 'model')
    current = plan(record, config, 'model')
    assert current['skin_color_version'] == 1
    assert current['params'] == legacy['params']
    assert current['signature'] != legacy['signature']
    record['character_material']['pbr'] = current
    tint = base_color_tint(record)
    assert tint[1] > record['mmd']['diffuse_color'][1]
    assert tint[2] > record['mmd']['diffuse_color'][2]
    assert base_color_tint(record, white=True) == record['mmd']['diffuse_color']

    record['textures']['base_color'] = {'path': 'manual_skin.png'}
    current['textures']['base_color'] = {'kind': 'manual'}
    assert base_color_tint(record) == (1., 1., 1.)
    del record['textures']['base_color']
    record['character_material']['pbr'] = legacy
    edited = plan(record, dict(config, character_skin_tone=''), 'model')
    assert 'skin_color_version' not in edited
    record['character_material']['pbr'] = edited
    assert base_color_tint(record) == record['mmd']['diffuse_color']
    replacement = 'skin_warm_wet' if preset == 'classic' else 'classic'
    changed = plan(record, dict(config, character_skin_material=replacement), 'model')
    assert changed['skin_color_version'] == 1
    assert 'skin_color_version' not in plan(material('hosiery'), config, 'model')


@pytest.mark.parametrize('preset', ['classic', 'skin_warm_wet', W5_DRY])
def test_skin_tones_compose_with_each_surface_and_respect_an_artist_texture(preset):
    source = material('skin')
    source['mmd']['diffuse_color'] = (.658, .323, .283)
    settings = dict(vars(Settings()), character_skin_material=preset)
    light = plan(source, settings, 'model')
    medium = plan(source, dict(settings, character_skin_tone='neutral_medium'), 'model')
    assert light['skin_tone'] == DEFAULT_SKIN_TONE
    assert medium['skin_tone'] == medium['role_skin_tone'] == 'neutral_medium'
    assert medium['params'] == light['params'] and medium['signature'] != light['signature']
    source['character_material']['pbr'] = light
    previous = base_color_tint(source)
    source['character_material']['pbr'] = medium
    assert all(0 < new < old for new,old in zip(base_color_tint(source),previous,strict=True))
    source['textures']['base_color'] = {'path': 'artist.png'}
    medium['textures']['base_color'] = {'kind': 'manual'}
    assert base_color_tint(source) == (1., 1., 1.)


def test_skin_tone_overrides_are_scoped_to_skin_and_can_inherit():
    cfg = vars(Settings(character_skin_tone='neutral_medium'))
    cfg['character_material_overrides'] = {'model': {'0': {'skin_tone': 'warm_tan'}}}
    face, lips, cloth = material('face'), material('lips', 1), material('cloth')
    for row in (face,lips):
        row['character_material']['pbr'] = plan(row, cfg, 'model')
    inherit_lip_face_defaults([face,lips], cfg, 'model')
    assert face['character_material']['pbr']['role_skin_tone'] == 'neutral_medium'
    assert lips['character_material']['pbr']['skin_tone'] == 'warm_tan'
    assert plan(face, cfg, 'other')['skin_tone'] == 'neutral_medium'
    assert 'skin_tone' not in plan(cloth, cfg, 'model')
    cfg['character_material_overrides']['model']['1'] = {'skin_tone': DEFAULT_SKIN_TONE}
    lips['character_material']['pbr'] = plan(lips, cfg, 'model')
    inherit_lip_face_defaults([face,lips], cfg, 'model')
    assert lips['character_material']['pbr']['skin_tone'] == DEFAULT_SKIN_TONE
    with pytest.raises(ValueError, match='未知角色肤色预设'):
        validate_settings({}, {'model': {'0': {'skin_tone': 'missing-preset'}}})


def test_lips_keep_the_imported_face_color_version():
    face, lips = material('face'), material('lips', 1)
    config = dict(vars(Settings()), character_skin_material='classic')
    face['character_material']['pbr'] = plan(face, config, 'model')
    lips['character_material']['pbr'] = plan(lips, {}, 'model')
    inherit_lip_face_defaults([face, lips], config, 'model')
    pbr = lips['character_material']['pbr']
    assert pbr['skin_color_version'] == pbr['face_parameter_source']['skin_color_version'] == 1
    assert plan(lips, {}, 'model')['skin_color_version'] == 1


def test_lips_inherit_warm_face_unless_selected_independently():
    face, lips = material('face'), material('lips',1)
    config = {'character_material_overrides': {'model': {'0': {'surface_preset':'skin_warm_wet'}}}}
    for row in (face, lips):
        row['character_material']['pbr'] = plan(row, config, 'model')
    inherit_lip_face_defaults([face,lips],config,'model')
    assert lips['character_material']['pbr']['surface_preset'] == 'skin_warm_wet'
    config['character_material_overrides']['model']['1'] = {'surface_preset':'classic'}
    lips['character_material']['pbr'] = plan(lips,config,'model')
    inherit_lip_face_defaults([face,lips],config,'model')
    assert 'surface_preset' not in lips['character_material']['pbr']


def test_all_visible_skin_presets_load_their_approved_hover_images(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PySide6 import QtCore, QtGui, QtWidgets
    from mmd_bridge import character_pbr_dialog as dialog

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    picker = dialog.surface_picker('skin')
    slot_picker = QtWidgets.QComboBox()
    dialog.populate_surface_previews(slot_picker, 'skin', inherit=True)
    previews = dialog.resource_root()/'resources/character_materials/Character_PBR/previews'
    for preset, filename in (('classic', 'skin_classic.png'), ('skin_warm_wet', 'skin_warm_wet.png'),
                             (W5_DRY, 'skin_w5_dry.png')):
        path = QtCore.QUrl.fromLocalFile(str(previews/filename))
        for combo in (picker, slot_picker):
            index = combo.findData(preset)
            assert index >= 0
            tip = combo.itemData(index, QtCore.Qt.ToolTipRole)
            assert filename in tip
            doc = QtGui.QTextDocument()
            doc.setHtml(tip)
            resource = doc.resource(QtGui.QTextDocument.ResourceType.ImageResource, path)
            assert resource.size() == QtCore.QSize(304, 181)
    app.processEvents()


def test_skin_tone_picker_loads_preview_and_slot_can_follow_the_role(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PySide6 import QtCore, QtGui, QtWidgets
    from mmd_bridge import character_pbr_dialog as dialog

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    source = material('skin')
    settings = vars(Settings(character_skin_tone='neutral_medium'))
    row = dict(source, pbr=plan(source,settings,'model'), source_record=source)
    window = dialog.CharacterPBRDialog({'model': '', 'sha256': 'model', 'texture_count': 0, 'materials': [row]}, settings)
    try:
        assert window.skin_tone.currentText() == '跟随角色'
        assert window.preview['skin_tone'] == 'neutral_medium'
        window.skin_tone.setCurrentIndex(window.skin_tone.findData('warm_tan'))
        assert window.preview['skin_tone'] == 'warm_tan'
        window.store()
        assert window.overrides['model']['0']['skin_tone'] == 'warm_tan'
        window.skin_tone.setCurrentIndex(0)
        window.store()
        assert 'skin_tone' not in window.overrides['model']['0']
        assert window.preview['skin_tone'] == 'neutral_medium'
        picker = dialog.skin_tone_picker()
        for key,(_,_,filename) in SKIN_TONE_PRESETS.items():
            index = picker.findData(key)
            tip = picker.itemData(index, QtCore.Qt.ToolTipRole)
            assert filename in tip
            doc = QtGui.QTextDocument()
            doc.setHtml(tip)
            source = QtCore.QUrl.fromLocalFile(str(dialog.resource_root()/'resources/character_materials/Character_PBR/previews'/filename))
            assert doc.resource(QtGui.QTextDocument.ResourceType.ImageResource,source).size() == QtCore.QSize(304,181)
    finally:
        window.close()
        app.processEvents()


def test_picker_uses_the_static_image_registered_for_each_preset(tmp_path, monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PySide6 import QtCore, QtGui, QtWidgets
    from mmd_bridge import character_pbr_dialog as dialog

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    monkeypatch.setattr(dialog, 'resource_root', lambda: tmp_path)
    previews = tmp_path/'resources/character_materials/Character_PBR/previews'
    previews.mkdir(parents=True)
    image = QtGui.QImage(8, 8, QtGui.QImage.Format_RGB32)
    image.fill(QtGui.QColor('#382830'))
    assert image.save(str(previews/'skin_warm_wet.png'))
    assert image.save(str(previews/'hosiery_y3_toe.png'))
    combo = dialog.surface_picker('skin')
    assert combo.currentData() == W5_DRY and combo.count() == 3
    assert combo.findData(W5_RAIN) < 0
    dialog.populate_surface_previews(combo, 'skin', selected=W5_RAIN)
    assert combo.currentData() == W5_RAIN
    dialog.populate_surface_previews(combo, 'skin', selected=W5_DRY)
    assert combo.currentData() == W5_DRY and combo.count() == 3
    classic = combo.findData('classic')
    warm = combo.findData('skin_warm_wet')
    assert '<img' not in combo.itemData(classic, QtCore.Qt.ToolTipRole)
    tip = combo.itemData(warm, QtCore.Qt.ToolTipRole)
    assert '<img' in tip and 'skin_warm_wet.png' in tip
    doc = QtGui.QTextDocument()
    doc.setHtml(tip)
    image_url = QtCore.QUrl.fromLocalFile(str(previews/'skin_warm_wet.png'))
    resource = doc.resource(QtGui.QTextDocument.ResourceType.ImageResource, image_url)
    assert not resource.isNull() and resource.size() == image.size()
    hose = dialog.surface_picker('hosiery')
    tip_index = hose.findData(Y3_TOE)
    assert tip_index >= 0 and 'hosiery_y3_toe.png' in hose.itemData(tip_index, QtCore.Qt.ToolTipRole)
    combo.show()
    combo.showPopup()
    view = combo.view()
    hotspot = view.visualRect(combo.model().index(warm, 0)).center()
    help_event = QtGui.QHelpEvent(QtCore.QEvent.Type.ToolTip, hotspot, view.viewport().mapToGlobal(hotspot))
    app.sendEvent(view.viewport(), help_event)
    # The configured desktop routes tooltip events to its own rich-text window.
    if hasattr(app, '_window_frames'):
        preview = app._window_frames.tooltip
        assert preview.isVisible() and preview.source is view.viewport()
        assert preview.text() == tip
        preview.dismiss()
    else:
        assert QtWidgets.QToolTip.text() == tip
        QtWidgets.QToolTip.hideText()
    combo.hidePopup()
    combo.setCurrentIndex(warm)
    assert combo.toolTip() == tip
    combo.close()
    app.processEvents()


def test_surface_change_preserves_an_explicit_parameter_equal_to_the_old_default(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    from PySide6 import QtWidgets
    from mmd_bridge.character_pbr_dialog import CharacterPBRDialog

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    record = material('skin')
    roughness = plan(record, {}, 'model')['params']['Roughness']
    config = {'character_material_overrides': {'model': {'0': {'params': {'Roughness': roughness}}}}}
    row = dict(record, pbr=plan(record, config, 'model'), source_record=record)
    dialog = CharacterPBRDialog({'model': '', 'sha256': 'model', 'texture_count': 0, 'materials': [row]}, config)
    try:
        dialog.surface.setCurrentIndex(dialog.surface.findData('skin_warm_wet'))
        dialog.store()
        assert dialog.overrides['model']['0']['surface_preset'] == 'skin_warm_wet'
        assert dialog.overrides['model']['0']['params'] == {'Roughness': roughness}
    finally:
        dialog.close()
        app.processEvents()
