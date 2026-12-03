"""PowerForge v2 prototype regression tests."""
from playwright.sync_api import expect
from conftest import choose, ROOT

def test_feedback_jobs_and_motion(load):
    page = load('design-system')
    assert page.get_by_role('heading',name='Interface foundations').is_visible()
    assert page.get_by_role('tabpanel',name='Foundations').is_visible()
    page.get_by_role('tab',name='Components').click()
    assert page.get_by_role('tabpanel',name='Components').is_visible()
    page.get_by_role('button',name='Primary action').click()
    assert page.get_by_text('Changes saved').count()>0
    page.get_by_role('button',name='Remove',exact=True).click()
    assert page.get_by_role('alertdialog').is_visible()
    page.get_by_role('button',name='Cancel').click()
    assert page.get_by_role('alertdialog').count()==0
    page.get_by_role('tab',name='API & Jobs').click()
    page.get_by_role('button',name='Load data').click()
    assert page.get_by_role('status',name='Loading equipment').count()==1
    page.wait_for_timeout(1250)
    assert page.get_by_text('BCH PRES').count()>=1
    page.get_by_role('button',name='Background refresh').click()
    assert page.get_by_text('Refreshing in background',exact=False).count()>0
    assert page.get_by_text('BCH PRES').count()>=1
    page.wait_for_timeout(1000)
    page.get_by_role('button',name='Simulate failure').click()
    page.wait_for_timeout(1250)
    assert page.get_by_text('Could not load equipment.',exact=False).count()>0
    page.get_by_role('button',name='Retry',exact=True).click()
    page.wait_for_timeout(1250)
    assert page.get_by_text('BCH PRES').count()>=1
    page.get_by_role('button',name='Simulate engineering save').click()
    page.wait_for_timeout(2300)
    assert page.get_by_text('CB-201').count()>0
    page.get_by_role('button',name='Start simulated job').click()
    page.wait_for_timeout(490)
    assert page.locator('.progress').get_attribute('aria-valuenow') != '0'
    page.get_by_role('button',name='Simulate partial failure').click()
    assert page.get_by_text('Partially completed',exact=True).count()>0
    page.get_by_role('button',name='Retry failed work').click()
    page.wait_for_timeout(4800)
    assert page.locator('#job-phase').inner_text()=='Complete'
    page.get_by_role('tab',name='Feedback & Forms').click()
    page.locator('#edit-tag').fill('')
    page.locator('#edit-voltage').fill('-5')
    page.get_by_role('button',name='Save changes').click()
    assert page.get_by_text('Equipment tag is required.').is_visible()
    page.locator('#edit-tag').fill('TX-101A')
    page.locator('#edit-voltage').fill('13.8')
    page.get_by_role('button',name='Discard changes').click()
    assert page.get_by_role('alertdialog').is_visible()
    page.get_by_role('button',name='Cancel').click()
    assert page.locator('#edit-tag').input_value()=='TX-101A'
    page.get_by_role('button',name='Save changes').click()
    page.wait_for_timeout(1150)
    assert page.locator('#draft-state').inner_text()=='Clean'
    page.get_by_role('tab',name='Motion & Accessibility').click()
    page.get_by_role('button',name='Move sample panel').click()
    assert 'moved' in page.locator('#motion-box').get_attribute('class')
    page.locator('#reduce-motion').check()
    assert 'manual-reduce-motion' in page.locator('body').get_attribute('class')
    page.get_by_role('tab',name='Feedback & Forms').focus()
    page.keyboard.press('ArrowRight')
    assert page.get_by_role('tab',name='Motion & Accessibility').get_attribute('aria-selected')=='true'

def test_select_keyboard_and_checkbox(load):
    page = load('design-system')
    page.get_by_role('tab',name='Selects & Checkboxes').click()
    combo=page.locator('#pf-controls-choice').locator('xpath=..').get_by_role('combobox')
    assert combo.count()==1, f'{combo.count()} comboboxes'
    assert combo.inner_text()=='All equipment types'
    assert combo.get_attribute('aria-expanded')=='false'
    combo.click()
    assert combo.get_attribute('aria-expanded')=='true'
    assert page.get_by_role('option',name='Synchronous Generator').is_visible()
    page.wait_for_timeout(230)
    page.get_by_role('option',name='2-Winding Transformer').click()
    assert page.locator('#pf-controls-choice').input_value()=='transformer'
    assert page.locator('#pf-controls-current').inner_text()=='Selected: 2-Winding Transformer'
    assert combo.get_attribute('aria-expanded')=='false'
    combo.focus();page.keyboard.press('ArrowDown')
    assert combo.get_attribute('aria-expanded')=='true'
    page.keyboard.press('End');page.keyboard.press('Enter')
    assert page.locator('#pf-controls-choice').input_value()=='motor'
    combo.focus();page.keyboard.press(' ');page.keyboard.press('Escape')
    assert combo.get_attribute('aria-expanded')=='false'
    assert combo.evaluate('(el)=>document.activeElement===el')
    assert page.locator('#pf-controls-disabled').is_disabled()
    disabled=page.locator('#pf-controls-disabled').locator('xpath=..').get_by_role('combobox')
    assert disabled.is_disabled()
    assert page.locator('#pf-demo-checked').is_checked()
    assert not page.locator('#pf-demo-unchecked').is_checked()
    assert page.locator('#pf-demo-mixed').evaluate('(el)=>el.indeterminate')
    assert page.locator('#pf-demo-disabled').is_disabled()
    page.locator('#pf-demo-unchecked').check()
    assert page.locator('#pf-demo-unchecked').is_checked()
    page.locator('#pf-demo-checked').focus();page.keyboard.press('Space')
    assert not page.locator('#pf-demo-checked').is_checked()

def test_dropdown_colors(load):
    page = load('design-system')
    page.get_by_role('tab',name='Selects & Checkboxes').click()
    combo=page.locator('#pf-controls-choice').locator('xpath=..').get_by_role('combobox')
    combo.click()
    selected=page.get_by_role('option',name='All equipment types')
    item=page.get_by_role('option',name='2-Winding Transformer')
    chosen=page.locator('#pf-controls-choice')
    # Open menu without moving pointer over selected option
    page.wait_for_timeout(190)
    assert selected.get_attribute('aria-selected')=='true'
    assert selected.evaluate('(el)=>getComputedStyle(el).backgroundColor')=='rgb(230, 238, 244)', 'Selected resting blue'
    assert item.evaluate('(el)=>getComputedStyle(el).backgroundColor')=='rgba(0, 0, 0, 0)' or item.evaluate('(el)=>getComputedStyle(el).backgroundColor')=='rgb(255, 255, 255)', 'Unselected resting background'
    item.hover();page.wait_for_timeout(210)
    assert item.evaluate('(el)=>getComputedStyle(el).backgroundColor')=='rgb(245, 248, 250)', 'Unselected hover should be #F5F8FA'
    assert selected.evaluate('(el)=>getComputedStyle(el).backgroundColor')=='rgb(230, 238, 244)', 'Selected remains blue when pointer elsewhere'
    assert chosen.input_value()=='all', 'Hover does not commit selection'
    selected.hover();page.wait_for_timeout(210)
    assert selected.evaluate('(el)=>getComputedStyle(el).backgroundColor')=='rgb(214, 227, 237)', 'Selected hover should darken to #D6E3ED'
    assert item.evaluate('(el)=>getComputedStyle(el).backgroundColor')=='rgba(0, 0, 0, 0)' or item.evaluate('(el)=>getComputedStyle(el).backgroundColor')=='rgb(255, 255, 255)'
    assert chosen.input_value()=='all'
    item.click()
    assert chosen.input_value()=='transformer'
    combo.click()
    newly_selected=page.get_by_role('option',name='2-Winding Transformer')
    page.wait_for_timeout(180)
    assert newly_selected.evaluate('(el)=>getComputedStyle(el).backgroundColor')=='rgb(230, 238, 244)'
    combo.focus();page.keyboard.press('Home')
    first=page.get_by_role('option',name='All equipment types')
    assert first.get_attribute('data-active')=='true'
    page.wait_for_timeout(200)
    assert first.evaluate('(el)=>getComputedStyle(el).backgroundColor')=='rgb(245, 248, 250)', 'Keyboard highlight matches neutral hover'
    assert newly_selected.evaluate('(el)=>getComputedStyle(el).backgroundColor')=='rgb(230, 238, 244)', 'Selection persists under keyboard navigation'
    page.keyboard.press('Escape')
    page.emulate_media(reduced_motion='reduce')
    combo.click()
    first.hover()
    assert all(float(v.strip()[:-1]) < .001 for v in first.evaluate('(el)=>getComputedStyle(el).transitionDuration').split(',')), 'Reduced-motion transition should be near zero'
    page.keyboard.press('Escape')


def test_shared_controls_consistency():
    css = (ROOT/'assets/powerforge-controls.css').read_text().strip()
    js = (ROOT/'assets/powerforge-controls.js').read_text().strip()
    files = list((ROOT/'prototypes').glob('*.html'))
    assert len(files) == 7
    for file in files:
        source = file.read_text()
        assert css in source, file.name
        assert js in source, file.name


def test_select_narrow_viewport(load):
    page = load('design-system', width=390, height=844)
    page.get_by_role('tab',name='Selects & Checkboxes').click()
    page.locator('#pf-controls-choice').locator('xpath=..').get_by_role('combobox').click()
    box = page.locator('.pf-select-menu:visible').bounding_box()
    assert box['x'] >= 0 and box['x'] + box['width'] <= 393, box
