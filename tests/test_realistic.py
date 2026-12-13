"""Realistic material policy and per-slot editor contract."""
import json

import pytest

from mmd_bridge import realistic as r
from mmd_bridge.character_pbr import plan, parameter_defaults, Y3_SHEER, validate_override, SURFACE_RECIPE_VERSIONS
from mmd_bridge.core import Settings
from mmd_bridge.desktop_flow import validate_fields


def material(name='stocking', tint=.02):
    return dict(id='A',pmx_index=0,name=name,textures={},mmd=dict(name_e=name,diffuse_color=[tint]*3,
                diffuse_alpha=1.),character_material=dict(alpha_mode='opaque'))


def mesh(backed=False):
    points=[(0.,0.,0.),(1.,0.,0.),(0.,0.,1.)]
    src=dict(name='stocking',name_e='',surface_count=9,pmx_index=0,diffuse=[1]*4)
    mats=[src]
    if backed:
        points.extend([(x,y-.002,z) for x,y,z in points[:]])
        mats.append(dict(src,name='skin',pmx_index=1,surface_count=3))
    return dict(evidence={0:dict(leg_weight_ratio=.93,head_weight_ratio=0.,near_leg_ratio=.9)},
                indices=[0,1,2]*3+([3,4,5] if backed else []), materials=mats,points=points,
                normals=[(0.,1.,0.)]*len(points),uvs=[(.02,.03),(.2,.02),(.2,.21)])


def cfg(**overrides):
    return dict(character_realistic=dict(version=1,suite=True),
                character_material_overrides={'model':{'0':overrides}})


@pytest.mark.parametrize('name',['face','lip','hair','eyelash','mouth','eye_shadow','teeth','sclera'])
def test_untouched_surfaces(name):
    assert plan(material(name),cfg(),'model')==plan(material(name),{},'model')


@pytest.mark.parametrize('kind',r.RECIPES)
def test_opt_in_and_priority(kind):
    rec=material(kind)
    c=cfg(type=kind)
    preset=r.RECIPES[kind][0]
    chosen=plan(rec,c,'model',mesh=mesh())
    assert chosen['surface_preset']==preset
    assert chosen['surface_recipe_version']==SURFACE_RECIPE_VERSIONS[preset]
    assert plan(rec,cfg(type=kind,surface_preset='classic'),'model',mesh=mesh()).get('surface_preset') is None
    c['character_realistic']['categories']={kind:False}
    orig=plan(rec,c,'model',mesh=mesh())
    assert orig.get('surface_preset') is None
    assert chosen['signature']!=orig['signature']
    c['character_realistic'].update(suite=False,categories={kind:True})
    assert plan(rec,c,'model',mesh=mesh())==chosen
    assert plan(rec,{},'model').get('surface_preset') is None


def test_legacy_and_specificity():
    assert Settings().character_realistic=={}
    assert 'HosierySheen' not in parameter_defaults('hosiery','legacy_v8',Y3_SHEER)
    assert plan(material(),dict(character_hosiery_material=Y3_SHEER),'model')['surface_preset']==Y3_SHEER
    c=cfg(surface_preset=Y3_SHEER)
    assert plan(material(),c,'model',mesh=mesh())['surface_preset']==Y3_SHEER
    assert plan(material(),c,'other',mesh=mesh())['surface_preset']==r.NYLON
    with pytest.raises(ValueError):
        validate_override(dict(hosiery_color='navy'))


@pytest.mark.parametrize('data',[None,{'version':True},{'version':1,'suite':1},{'version':2},
    {'version':1,'categories':{'face':True}},{'version':1,'categories':{'iris':1}},
    {'version':1,'hosiery_color':'invalid'}])
def test_validate_schema(data):
    with pytest.raises(ValueError):
        validate_fields(dict(character_realistic=data))


@pytest.mark.parametrize('name',['shoe','cotton stockings','leggings','pants','leg','skin','白色皮肤','深色皮肤','socks','靴','棉袜'])
def test_color_alone_cannot_convert(name):
    assert plan(material(name),cfg(),'model',mesh=mesh()).get('surface_preset')!=r.NYLON


def test_ambiguous_head_and_hidden():
    data=mesh()
    data['evidence'][0]['head_weight_ratio']=.24
    rec=material('body')
    decision=plan(rec,cfg(),'model',mesh=data)
    assert decision['status']=='needs_review' and 'surface_preset' not in decision
    assert plan(material('stockings'),cfg(params={'Opacity':0}),'model',mesh=data)['alpha_mode']=='masked'
    data['evidence'][0]['near_leg_ratio']=0.
    assert plan(material(),cfg(),'model',mesh=data)['status']=='needs_review'


def test_tint_and_alpha():
    rec=material('白丝',.82)
    pbr=plan(rec,cfg(),'model',mesh=mesh(True))
    assert pbr['hosiery_color']=='white' and pbr['alpha_mode']=='translucent'
    assert pbr['params']['Roughness']==r.WHITE['Roughness']
    black=plan(rec,cfg(hosiery_color='black',params={'HosierySheen':1.3}),'model',mesh=mesh(True))
    assert black['hosiery_color']=='black' and black['params']['HosierySheen']==1.3
    assert black['signature']!=pbr['signature']
    painted=plan(rec,cfg(),'model',mesh=mesh())
    assert painted['printed_hosiery'] and painted['alpha_mode']=='opaque'
    assert plan(rec,cfg(alpha_mode='masked'),'model',mesh=mesh(True))['alpha_mode']=='masked'
    rec['character_material']['alpha_mode']='translucent'
    assert plan(rec,cfg(),'model',mesh=mesh())['status']=='needs_review'
    assert plan(rec,cfg(alpha_mode='translucent'),'model',mesh=mesh())['status']=='ready'


def test_atlas_and_changed_binding(tmp_path):
    from PySide6 import QtGui as G
    path=tmp_path/'atlas.png'
    image=G.QImage(96,32,G.QImage.Format_RGBA8888)
    image.fill(G.QColor('#FFFCEE'))
    def swatch(color):
        painter=G.QPainter(image)
        painter.fillRect(0,0,32,32,G.QColor(color))
        painter.end()
        assert image.save(str(path))
    rec=material('stocking',1.)
    rec['textures']['base_color']={'path':str(path)}
    swatch('#232329')
    old=plan(rec,cfg(),'model',mesh=mesh())
    assert old['hosiery_color']=='black' and old['realistic_analysis']['swatch']=='#232329'
    rec['character_material']['pbr']=old
    assert plan(rec,cfg(),'model')['hosiery_color']=='black'
    swatch('#FFFFFF')
    assert plan(rec,cfg(),'model')['status']=='needs_review'
    assert plan(rec,cfg(),'model',mesh=mesh())['hosiery_color']=='white'
    swatch('#DC2950')
    review=plan(rec,cfg(),'model',mesh=mesh())
    assert review['status']=='needs_review' and 'surface_preset' not in review
    assert plan(rec,cfg(hosiery_color='source'),'model',mesh=mesh())['hosiery_color']=='source'


def test_statistics_transparent_mixed_warm():
    black=(.02,.02,.02,1)
    white=(1,1,1,1)
    assert r.statistics([black,(1,1,1,0)],white[:3])['color']=='black'
    assert r.statistics([black,white],white[:3])['color'] is None
    assert r.statistics([(.89,.70,.58,1)],white[:3])['color'] is None
    assert r.statistics([white],black[:3])['color']=='black'


def test_editor(monkeypatch,tmp_path):
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    monkeypatch.setenv('MMDBRIDGE_HOME',str(tmp_path))
    from PySide6 import QtWidgets as W
    from mmd_bridge.character_pbr_dialog import CharacterPBRDialog, RealisticPicker
    app=W.QApplication.instance() or W.QApplication([])
    picker=RealisticPicker()
    assert picker.value()=={}
    picker.suite.setCurrentIndex(1)
    picker.categories['metal'].setCurrentIndex(1)
    picker.color.setCurrentIndex(2)
    saved=json.loads(json.dumps(picker.value()))
    assert saved==dict(version=1,suite=True,categories={'metal':False},hosiery_color='white')
    picker.restore({})
    assert picker.value()=={}
    picker.restore(saved)
    assert picker.value()==saved
    pbr=plan(material(),cfg(),'model',mesh=mesh())
    row=dict(pmx_index=0,name='stocking',pbr=pbr,source_record=material())
    snapshot=dict(model='stub.pmx',sha256='model',materials=[row],texture_count=0,analysis_mesh=mesh())
    dialog=CharacterPBRDialog(snapshot,cfg())
    assert dialog.effective_surface_preset()==r.NYLON
    assert '基础色' in dialog.evidence.toPlainText()
    dialog.hosiery_color.setCurrentIndex(dialog.hosiery_color.findData('white'))
    assert dialog.preview['hosiery_color']=='white'
    dialog.params['HosieryThickness'].setValue(.762)
    dialog.store()
    assert dialog.entries['0']['hosiery_color']=='white'
    assert dialog.entries['0']['params']['HosieryThickness']==.762
    dialog.close()
    app.processEvents()


def test_hidden_underlay_no_longer_authorizes_transmission():
    settings = cfg()
    geometry = mesh(True)
    assert plan(material(),settings,'model',mesh=geometry)['alpha_mode']=='translucent'
    settings['character_material_overrides']['model']['1']={'params':{'Opacity':0.}}
    assert plan(material(),settings,'model',mesh=geometry)['alpha_mode']=='opaque'


def test_preflight_carries_nonblocking_review(monkeypatch):
    from mmd_bridge import desktop_flow, character_pbr
    monkeypatch.setattr(Settings,'validate',lambda self: {})
    monkeypatch.setattr(character_pbr,'inspect_model',lambda path,cfg:dict(materials=[
        dict(name='skin',pmx_index=1,pbr={'realistic_analysis':{'reason':'check'},'issues':['check']}),
        dict(name='satin',pmx_index=2,pbr={'surface_preset':'real_satin'})]))
    row=Settings(flow='character',model='a.pmx',character_material_profile='character_pbr',
                 character_realistic={'version':1,'suite':True})
    label,ok,result=desktop_flow.preflight(row)[0]
    assert ok and result['realistic']['matched']==1
    assert result['realistic']['review']==[dict(name='skin',slot=1,reasons=['check'])]


def test_hover_assets(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    from PySide6 import QtWidgets as W, QtGui as G, QtCore as C
    from mmd_bridge.character_pbr_dialog import RealisticPicker, resource_root
    app=W.QApplication.instance() or W.QApplication([])
    widget=RealisticPicker()
    widget.suite.setCurrentIndex(1)
    for kind,(key,_) in r.RECIPES.items():
        combo=widget.categories[kind]
        assert key+'.png' in combo.toolTip() and key+'.png' in combo.itemData(2,C.Qt.ToolTipRole)
    for key in (*r.DEFAULTS, 'real_nylon_black', 'real_nylon_white'):
        path=resource_root()/'resources/character_materials/Character_PBR/previews'/(key+'.png')
        assert G.QImage(str(path)).size()==C.QSize(608,342)
    widget.close()
    app.processEvents()


@pytest.mark.parametrize('kind,preset,expected', [
    ('skin', 'real_skin', dict(DetailStrength=.015, FabricRoughnessVariation=.027)),
    ('hosiery', r.NYLON, dict(HosieryKnitScale=.43, HosieryKnitContrast=.55)),
])
def test_fine_surfaces_preserve_v1_and_manual_parameters(kind, preset, expected):
    rec = material(kind)
    current = plan(rec, cfg(type=kind), 'model', mesh=mesh())
    assert current['surface_recipe_version'] == 2
    assert expected.items() <= current['params'].items()
    rec['character_material']['pbr'] = dict(current, surface_recipe_version=1)
    old = plan(rec, cfg(type=kind), 'model', mesh=mesh())
    assert old['surface_recipe_version'] == 1
    assert r.V1_DEFAULTS[preset].items() <= old['params'].items()
    assert old['signature'] != current['signature']
    key = next(iter(expected))
    edited = plan(rec, cfg(type=kind, params={key:.7}), 'model', mesh=mesh())
    assert edited['params'][key] == .7


def test_w5_fine_dry_skin_affects_new_body_only():
    settings = vars(Settings())
    body = material('skin')
    pbr = plan(body, settings, 'model')
    assert pbr['surface_recipe_version'] == 4
    assert plan(material('face'), settings, 'model')['surface_recipe_version'] == 3
    body['character_material']['pbr'] = dict(pbr, surface_recipe_version=3)
    assert plan(body, settings, 'model')['surface_recipe_version'] == 3
