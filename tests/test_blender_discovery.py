from mmd_bridge.discovery import blender_supported, preferred_blender


def test_registered_blender_53_is_preferred_for_combined_work():
    items = [
        {'kind': 'blender', 'path': 'legacy', 'version': '4.3.2'},
        {'kind': 'blender', 'path': 'current', 'version': '5.2.2'},
        {'kind': 'blender', 'path': 'steam', 'version': '5.3.0'},
    ]
    assert preferred_blender(items) == preferred_blender(items, character=True) == 'steam'
    assert blender_supported((5, 3, 0)) and blender_supported('4.3.2', character=True)
    assert not blender_supported('4.3.2')
