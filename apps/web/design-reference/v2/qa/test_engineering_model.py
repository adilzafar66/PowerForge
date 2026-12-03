"""PowerForge v2 prototype regression tests."""
from playwright.sync_api import expect
from conftest import ROOT


def select_for_validation(page, selector, value):
    # Exercise topology validation independently of the portalled select widget.
    # The actual select pointer and keyboard contracts are tested in test_design_system.
    page.locator(selector).evaluate("(el, value) => {el.value = value; el.dispatchEvent(new Event('input', {bubbles: true})); el.dispatchEvent(new Event('change', {bubbles: true}));}", value)
    assert page.locator(selector).input_value() == value

def test_topology_lifecycle(load):
    page = load('topology')
    assert page.get_by_role('heading',name='Topology').is_visible()
    assert page.get_by_role('heading',name='Nodes').is_visible()
    assert page.get_by_role('heading',name='Connections').is_visible()
    page.locator('[data-inspect="node:n2"]').click()
    assert page.get_by_label('Topology quick details').is_visible()
    assert page.get_by_text('Application-managed terminals cannot',exact=False).count()==0
    assert page.get_by_role('button',name='Remove',exact=True).count()==0
    page.locator('[data-inspect="connection:c1"]').click()
    assert page.get_by_label('Topology quick details').is_visible()
    page.get_by_role('button',name='Edit connection').click()
    assert page.get_by_role('dialog',name='Edit Connection').is_visible()
    select_for_validation(page, '#from', 'n2')
    select_for_validation(page, '#to', 'n2')
    page.get_by_role('button',name='Save changes').click()
    assert page.get_by_text('Select two different active endpoint nodes.').is_visible()
    select_for_validation(page, '#to', 'n3')
    page.locator('#voltage').fill('600')
    select_for_validation(page, '#unit', 'V')
    page.get_by_role('button',name='Save changes').click()
    assert page.get_by_label('Topology quick details').is_visible()
    assert page.locator('.inspector').get_by_text('600 V').is_visible()
    page.get_by_role('button',name='Add Electrical Node').click()
    page.get_by_label('Display label (optional)').fill('Auxiliary junction')
    page.get_by_role('button',name='Create',exact=True).click()
    assert page.get_by_text('Auxiliary junction',exact=False).count()>0
    page.locator('[data-inspect="node:n4"]').click()
    page.get_by_role('button',name='Remove',exact=True).click()
    assert page.get_by_role('alertdialog').is_visible()
    assert 'will NOT restore' in page.get_by_role('alertdialog').inner_text()
    page.get_by_role('alertdialog').get_by_role('button',name='Remove').click()
    assert page.get_by_text('Removed objects').count()>0
    select_for_validation(page, '#life', 'ALL')
    page.locator('[data-inspect="connection:c2"]').click()
    assert page.get_by_label('Topology quick details').is_visible()
    assert page.get_by_role('button',name='Restore').is_disabled()
    assert page.get_by_text('Restore both endpoint nodes before restoring this connection.').count()>0
    page.locator('[data-inspect="node:n4"]').click()
    page.get_by_role('button',name='Restore').click()
    page.locator('[data-inspect="connection:c2"]').click()
    page.get_by_role('button',name='Restore').click()
    select_for_validation(page, '#mode', 'readonly')
    assert page.get_by_text('This revision is superseded.',exact=False).is_visible()
    assert page.get_by_role('button',name='Add Electrical Node').count()==0


def test_equipment_quick_details_and_editor(load):
    page = load('equipment')
    page.locator('[data-equipment]').first.click()
    expect(page.get_by_label('Equipment quick details')).to_be_visible()
    page.locator('#edit-equipment').click()
    expect(page.get_by_role('tab', name='Attributes')).to_have_attribute('aria-selected','true')
    page.get_by_role('tab',name='General').click()
    expect(page.get_by_text('General information',exact=True)).to_be_visible()
    page.get_by_role('tab',name='Terminals').click()
    expect(page.get_by_text('Equipment terminals',exact=True)).to_be_visible()
    page.locator('#back-equipment').click()
    expect(page.get_by_label('Equipment quick details')).to_be_visible()
