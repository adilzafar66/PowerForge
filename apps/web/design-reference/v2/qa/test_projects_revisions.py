"""PowerForge v2 prototype regression tests."""
import pytest
from playwright.sync_api import expect
from conftest import choose, ROOT

def test_project_lifecycle(load):
    page = load('projects')
    assert page.get_by_role('heading',name='Projects').is_visible()
    assert page.locator('tbody tr').count()==6
    page.get_by_label('Search projects').fill('ferries')
    assert page.locator('tbody tr').count()==2
    page.get_by_label('Search projects').fill('')
    page.get_by_role('button',name='Cancelled').click()
    assert page.locator('tbody tr').count()==1
    page.get_by_role('button',name='All',exact=False).click()
    page.get_by_role('button',name='New Project').click()
    assert page.get_by_role('heading',name='Create Project').is_visible()
    page.locator('#create-submit').click()
    assert page.locator('#error-new-name').inner_text()=='Project name is required.'
    page.locator('#new-number').fill('PF-2026-007')
    page.locator('#new-name').fill('Ridgeline Substation')
    page.locator('#new-client').fill('Acme Energy LLC')
    page.locator('#first-revision-check').check()
    assert page.locator('#first-revision-fields').is_visible()
    page.locator('#new-rev-id').fill('IFC 001')
    page.locator('#create-submit').click()
    page.wait_for_timeout(730)
    assert page.get_by_role('heading',name='Ridgeline Substation').is_visible()
    page.get_by_role('button',name='Edit details').click()
    page.wait_for_timeout(350)
    assert page.get_by_role('heading',name='Edit Project').is_visible()
    assert page.locator('#save-project').is_disabled()
    page.locator('#edit-name').fill('Ridgeline Substation Expansion')
    assert page.locator('#save-project').is_enabled()
    page.locator('#save-project').click()
    page.wait_for_timeout(580)
    assert page.get_by_role('heading',name='Ridgeline Substation Expansion').is_visible()
    page.get_by_role('button',name='Pause').click()
    page.get_by_role('button',name='Pause project').click()
    assert page.get_by_text('Paused',exact=True).count()>=1
    page.get_by_role('button',name='Resume').click()
    page.get_by_role('button',name='Resume project').click()
    assert page.get_by_text('Active',exact=True).count()>=1
    page.locator('#nav-projects').click()
    assert page.locator('tbody tr').count()==7

def test_unified_overview(load):
    page = load('projects')
    page.locator('tbody tr').first.click()
    assert page.get_by_role('heading',name='BC Ferries FMU').is_visible()
    assert page.locator('.head .eyebrow').count()==0
    details=page.locator('.overview-block[aria-label="Project details"]')
    activity=page.locator('.overview-block[aria-label="Revision activity"]')
    assert details.count()==1 and activity.count()==1
    assert details.bounding_box()['y']<activity.bounding_box()['y']
    assert page.get_by_role('button',name='Edit details').is_visible()
    assert page.get_by_role('heading',name='Project lifecycle').is_visible()
    assert page.get_by_role('heading',name='Project summary').is_visible()
    assert page.get_by_role('heading',name='Revision history').is_visible()
    assert page.get_by_text('Continue with IFC 123').is_visible()
    assert page.locator('.history-row').count()==3
    assert page.get_by_role('button',name='Open active revision').is_visible()
    page.wait_for_timeout(360)
    # Test a history-row click dispatch without navigating across blocked local pages.
    page.evaluate("openRevisionDetail=(id)=>window.__openedRevision=id")
    page.locator('.history-row[data-open-revision="ifc124"]').click()
    assert page.evaluate('window.__openedRevision')=='ifc124'
    page.get_by_role('button',name='Edit details').click()
    assert page.get_by_role('heading',name='Edit Project').is_visible()
    page.locator('#edit-name').fill('BC Ferries FMU - Revised')
    page.locator('#save-project').click();page.wait_for_timeout(610)
    assert page.get_by_role('heading',name='BC Ferries FMU - Revised').is_visible()
    page.evaluate("view='list';render()")
    assert page.get_by_role('heading',name='Projects').is_visible()
    page.get_by_role('button',name='New Project').click()
    assert page.get_by_role('heading',name='Create Project').is_visible()

def test_revision_list_and_activation(load):
    page = load('project-revisions')
    page.locator('#nav-revisions').click()
    assert page.locator('h1').first.inner_text() == 'Revisions'
    assert page.locator('tr[data-open-revision]').count() == 3
    page.locator('[data-filter="draft"]').click()
    assert page.locator('tr[data-open-revision]').count() == 1
    page.locator('[data-filter="all"]').click()
    page.locator('[data-open-revision="ifc124"]').first.click();page.wait_for_timeout(430)
    page.locator('[data-action="activate-current"]').click()
    page.locator('[data-action="confirm-activate"]').click()
    assert 'IFC 124' in page.locator('h1').first.inner_text()
    page.locator('#nav-revisions').click();page.wait_for_timeout(340)
    page.locator('[data-action="create-revision"]').click()
    page.locator('#new-identifier').fill('IFC 125')
    page.locator('#new-description').fill('Updated protection device specifications')
    page.locator('#create-revision-form').evaluate('form => form.requestSubmit()')
    page.wait_for_timeout(450)
    page.locator('#revision-chevron').click()
    page.locator('[data-switch="ifc123"]').click();page.wait_for_timeout(420)
    assert 'IFC 123' in page.locator('h1').first.inner_text()

def test_revision_metadata(load):
    page = load('project-revisions')
    assert page.locator('h1').first.inner_text()=='Revisions'
    page.locator('#revision-label').click();page.wait_for_timeout(340)
    assert page.locator('[data-action="edit-revision"]').count()==1
    # Contextual placement: metadata editor belongs to Revision Information, not the page header.
    assert page.locator('.head [data-action="edit-revision"]').count()==0
    card_header=page.locator('.card-top').filter(has=page.get_by_role('heading', name='Revision Information'))
    assert card_header.locator('[data-action="edit-revision"]').count()==1
    assert card_header.locator('[data-action="edit-revision"]').get_attribute('aria-label')=='Edit revision information'
    page.locator('[data-action="edit-revision"]').click()
    assert page.locator('#edit-revision-form').count()==1
    assert page.locator('#save-revision').is_disabled()
    page.wait_for_timeout(400)
    page.locator('#edit-identifier').fill('IFC 123 R1')
    page.locator('#edit-description').fill('Updated equipment ratings and system model assumptions')
    page.locator('#edit-frequency').fill('60')
    page.locator('#edit-phase').evaluate("el => { el.value='3'; el.dispatchEvent(new Event('change',{bubbles:true})) }")
    assert page.locator('#save-revision').is_enabled()
    page.wait_for_timeout(150)
    # Validate duplicate identifiers
    page.locator('#edit-identifier').fill('IFC 124')
    page.locator('#save-revision').click()
    assert 'already exists' in page.locator('#edit-error').inner_text()
    # Validate frequency
    page.locator('#edit-identifier').fill('IFC 123 R1')
    page.locator('#edit-frequency').fill('-1')
    page.locator('#save-revision').click()
    assert 'greater than zero' in page.locator('#edit-error').inner_text()
    page.locator('#edit-frequency').fill('60')
    # Unsaved changes guard
    page.locator('[data-action="close-drawer"]').last.click()
    assert page.locator('#discard-heading').count()==1
    page.locator('[data-action="keep-editing"]').click()
    assert page.locator('#edit-revision-form').count()==1
    page.locator('#save-revision').click()
    assert page.locator('#edit-revision-form').count()==0
    assert 'IFC 123 R1' in page.locator('.head h1').inner_text()
    assert 'IFC 123 R1' in page.locator('#side-revision-label').inner_text()
    assert '60 Hz' in page.locator('.detail-grid').first.inner_text()
    assert '3 phase' in page.locator('.detail-grid').first.inner_text()
    page.wait_for_timeout(400)
    # Cancel discard guard: no edit applied
    page.locator('[data-action="edit-revision"]').click()
    page.locator('#edit-description').fill('Unsaved test value')
    page.locator('[data-action="close-drawer"]').last.click()
    page.locator('[data-action="discard-revision-edit"]').click()
    assert 'Unsaved test value' not in page.locator('.head').inner_text()
    # Superseded read-only navigation
    page.locator('#nav-revisions').click();page.wait_for_timeout(320)
    page.locator('[data-open-revision="ifc122"]').first.click();page.wait_for_timeout(320)
    assert page.locator('[data-action="edit-revision"]').count()==0
    # Create and activate remain available
    page.locator('#nav-revisions').click();page.wait_for_timeout(320)
    page.locator('[data-action="create-revision"]').click()
    assert page.locator('#create-revision-form').count()==1
    page.locator('#new-identifier').fill('IFC 125')
    page.locator('#create-revision-form').evaluate('form => form.requestSubmit()')
    assert 'IFC 125' in page.locator('.head h1').inner_text()



@pytest.mark.xfail(strict=True, reason="Known prototype regression: duplicate Active Revision card and empty-rail layout from v1; restore the approved unified overview")
def test_no_duplicate_active_revision_card(load):
    page = load("projects")
    page.locator("tbody tr").first.click()
    # Approved layout: no secondary Active Revision summary card or empty two-column rail.
    assert page.locator('.overview-block[aria-label="Revision activity"] .overview-aside').count()==0
    assert page.get_by_text('ACTIVE REVISION',exact=True).count()==0
    assert page.locator('.revision-activity-stack > .card').count()==2
    for cls in ['revision-work-card', 'revision-history-card']:
     bounds=page.locator('.revision-activity-stack').bounding_box()
     cb=page.locator('.'+cls).bounding_box()
     assert abs(cb['width']-bounds['width'])<2, (cls,bounds,cb)
