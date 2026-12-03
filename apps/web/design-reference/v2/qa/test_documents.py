"""PowerForge v2 prototype regression tests."""
from playwright.sync_api import expect
from conftest import choose, ROOT

def test_register_and_metadata(load):
    page = load('documents')
    assert page.get_by_role('heading',name='Documents',exact=True).count()==1
    assert page.locator('#doc-rows tr').count()==5
    assert page.locator('#inspector').is_hidden()

    page.locator('[data-row="d2"]').click()
    assert page.locator('#inspector').is_visible()
    assert page.locator('#accept-ai').is_visible()
    # Changing a draft and then selecting another record must demand explicit discard.
    page.locator('#metadata-form textarea[name="notes"]').fill('Draft notes not saved')
    page.locator('[data-row="d1"]').click()
    assert page.get_by_role('dialog',name='PowerForge dialog').is_visible()
    assert 'unsaved' in page.locator('#modal-overlay').inner_text().lower()
    page.locator('[data-modal="close"]').first.click()
    assert page.locator('#metadata-form textarea[name="notes"]').input_value()=='Draft notes not saved'
    page.locator('#close-inspector').click()
    page.locator('[data-modal="discard"]').click()
    assert page.locator('#inspector').is_hidden()

    page.locator('[data-view="review"]').click()
    assert page.locator('#doc-rows tr').count()==2
    page.locator('#search').fill('no-match-filename')
    assert page.locator('#doc-rows tr').count()==0
    assert page.locator('#empty-title').inner_text()=='No matching documents'
    page.locator('#search').fill('')
    page.locator('#filter-toggle').click()
    assert page.locator('#filter-panel').is_visible()
    # Real mouse interaction with the portalled custom select; not a native-select shortcut.
    trigger=page.locator('#filter-panel .pf-select-trigger').nth(1)
    trigger.click()
    options=page.get_by_role('option',name='Inherited')
    options.hover()
    page.wait_for_timeout(220)
    assert options.evaluate('el => getComputedStyle(el).backgroundColor')=='rgb(245, 248, 250)'
    options.click()
    assert page.locator('#filter-panel').is_visible()
    assert page.locator('#doc-rows tr').count()==1
    trigger.click()
    selected=page.get_by_role('option',name='Inherited')
    assert selected.get_attribute('aria-selected')=='true'
    assert selected.evaluate('el => getComputedStyle(el).backgroundColor')=='rgb(230, 238, 244)'
    selected.hover()
    page.wait_for_timeout(220)
    assert selected.evaluate('el => getComputedStyle(el).backgroundColor')=='rgb(214, 227, 237)'
    trigger.press('Escape')
    page.locator('#clear-filters').click()
    page.locator('#filter-toggle').click()
    page.locator('[data-view="all"]').click()

    page.locator('[data-row="d3"]').click()
    page.locator('#demo-progress').click()
    assert page.locator('[data-row="d3"]').inner_text().find('15/18 pages')>=0
    page.locator('#close-inspector').click()
    page.locator('#add-docs').click()
    page.locator('[data-do="reuse"]').click()
    assert page.locator('#modal-overlay').is_visible()
    page.locator('[data-modal="save-reuse"]').click()
    assert page.locator('#doc-rows tr').count()==6
    page.locator('#rev-toggle').click()
    page.locator('[data-revision="IFC 122"]').click()
    assert page.locator('#add-docs').is_disabled()
    page.locator('[data-row="d1"]').click()
    assert page.locator('#metadata-form input[name="number"]').is_disabled()


def test_coverage_and_extraction_filter(load):
    page = load('documents')
    expect(page.locator('[data-row="d1"]')).to_contain_text('3 of 5 document pages')
    expect(page.locator('[data-row="d1"]')).to_contain_text('3/4 requested succeeded')
    expect(page.locator('[data-row="d2"]')).to_contain_text('Completed · selected pages')
    page.locator('#filter-toggle').click()
    choose(page, '#filter-extraction', 'partial')
    expect(page.locator('#doc-rows tr')).to_have_count(1)
    expect(page.locator('[data-row="d1"]')).to_be_visible()


def test_bulk_selection_and_cancel_scope(load):
    page = load('documents')
    expect(page.locator('[data-pf20-select="d3"]')).to_be_disabled()
    page.locator('[data-pf20-select="d1"]').check()
    page.locator('[data-pf20-select="d2"]').check()
    page.locator('#search').fill('FMU_E101')
    expect(page.locator('body')).to_contain_text('1 hidden by current filters')
    page.locator('#pf20-bulk-start').click()
    expect(page.locator('#pf20-modal')).to_contain_text('2 eligible documents')
    page.locator('[data-range="d2"]').fill('1–2')
    page.locator('#pf20-consent').check()
    page.locator('#pf20-launch').click()
    page.locator('#search').fill('')
    expect(page.locator('#pf20-batches')).to_contain_text('2 active')
    page.locator('[data-row="d1"]').click()
    expect(page.locator('#inspector')).to_contain_text('Equipment recognition')
    page.locator('#inspector [data-pf20="cancel-doc"]').click()
    expect(page.locator('#pf20-modal')).to_contain_text('Other documents in the batch continue')
    page.locator('[data-pf20="confirm-cancel"]').click()
    expect(page.locator('#pf20-batches')).to_contain_text('1 active')
    expect(page.locator('[data-row="d1"]')).to_contain_text('Cancelled')
    expect(page.locator('[data-row="d2"]')).to_contain_text('Queued')
    page.locator('[data-pf20="cancel-batch"]').click()
    page.locator('[data-pf20="confirm-cancel"]').click()
    expect(page.locator('#pf20-batches')).to_be_hidden()
    expect(page.locator('[data-row="d2"]')).to_contain_text('Cancelled')


def test_page_limits_and_consent(load):
    page = load('documents')
    page.locator('[data-row="d6"]').click()
    page.locator('[data-pf20-start="d6"]').click()
    field = page.locator('[data-range="d6"]')
    expect(field).to_have_value('1–50')
    expect(page.locator('#pf20-launch')).to_be_disabled()
    page.locator('#pf20-consent').check()
    page.locator('[data-pf20="all-pages"]').click()
    expect(page.locator('#pf20-modal')).to_contain_text('Maximum 50 pages per document')
    expect(page.locator('#pf20-launch')).to_be_disabled()
    for invalid in ('0', '114', '5–2', 'abc', ''):
        field.fill(invalid)
        expect(page.locator('#pf20-launch')).to_be_disabled()
    field.fill('1–3, 8')
    expect(page.locator('#pf20-preview')).to_contain_text('4 selected pages')
    # Editing the selection invalidates consent, even after recovering from an error.
    expect(page.locator('#pf20-consent')).not_to_be_checked()
    expect(page.locator('#pf20-launch')).to_be_disabled()
    page.locator('#pf20-consent').check()
    expect(page.locator('#pf20-launch')).to_be_enabled()
    page.keyboard.press('Escape')
    expect(page.locator('#pf20-modal')).to_be_hidden()


def test_retry_preserves_stage_one_and_run_identity(load):
    page = load('documents')
    page.locator('[data-row="d1"]').click()
    page.locator('#inspector [data-pf20="retry-run"]').click()
    expect(page.locator('#pf20-modal')).to_contain_text('Successful recognition and attribute stages are preserved')
    page.locator('[data-pf20="confirm-retry"]').click()
    expect(page.locator('#inspector')).to_contain_text('4/4')
    expect(page.locator('#inspector')).to_contain_text('3/4')
    expect(page.locator('#inspector')).to_contain_text('Previous results')
    page.locator('#inspector [data-pf20="advance"]').click()
    expect(page.locator('[data-row="d1"]')).to_contain_text('Completed · selected pages')
    assert page.evaluate("PF20.runs('d1').map(r=>r.id)") == ['run-03', 'run-02']
    assert page.evaluate("PF20.latest('d1').ok") == [1,2,3,5]


def test_register_narrow_viewport(load):
    page = load('documents', width=390, height=844)
    assert page.locator('.table-wrap').evaluate('el=>el.scrollWidth>el.clientWidth')
    assert page.locator('.main').evaluate('el=>getComputedStyle(el).overflowX') == 'hidden'


def test_preparation_failure_recovery_and_viewer_handoff(load):
    page = load('documents')
    page.locator('[data-row="d6"]').click()
    page.locator('[data-pf20-start="d6"]').click()
    page.locator('[data-range="d6"]').fill('1')
    page.locator('#pf20-consent').check()
    page.locator('#pf20-launch').click()
    page.locator('#inspector [data-pf20="advance"]').click()
    expect(page.locator('#inspector')).to_contain_text('Preparing source pages automatically')
    page.locator('#inspector [data-pf20="fail"]').click()
    expect(page.locator('[data-row="d6"]')).to_contain_text('Failed')
    page.locator('#inspector [data-pf20="retry-run"]').click()
    page.locator('[data-pf20="confirm-retry"]').click()
    expect(page.locator('#inspector')).to_contain_text('Preparing source pages automatically')
    # Seed the viewer from the register's simulated browser storage, not a backend.
    viewer = load('document-evidence', query='?doc=d6&tab=history', storage=page.evaluate('window.__testStorage'))
    viewer.locator('#tab-logs').click()
    expect(viewer.locator('#panel-content')).to_contain_text('Current operation')
    expect(viewer.locator('#panel-content')).to_contain_text('Preparing source pages automatically')
