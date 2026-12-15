"""Browser coverage for public manual pages linked from the home page."""

import pytest
from playwright.sync_api import expect

from testing.definitions import Users
from testing.resources import SitePage


# @template manual/macros.html::disclosure
# @template manual/content/quickstart.html::guide_item
@pytest.mark.e2e
@pytest.mark.parametrize('mobile', [False, True], ids=['desktop', 'mobile'])
def test_quickstart_orientation_disclosures(get_user, mobile):
    anonymous = get_user(Users.ANONYMOUS)
    anonymous.go(SitePage(url='/manual/quickstart'))
    anonymous.mobile = mobile
    content = anonymous.locate('[data-role="manual-content"]')
    expect(content.get_by_text('Documents save themselves', exact=True)).to_be_visible()
    expect(content.get_by_text('Forms wait for you', exact=True)).to_be_visible()
    for title in (
        'Home and navigation', 'Pages, images, and files',
    ):
        disclosure = content.locator('details').filter(
            has=anonymous.page.locator('summary').get_by_text(title, exact=True),
        )
        summary = disclosure.locator('summary')
        expect(disclosure).not_to_have_attribute('open', '')
        expect(disclosure.locator('li').first).not_to_be_visible()
        summary.click()
        expect(disclosure.locator('li').first).to_be_visible()
        assert anonymous.page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1')
        summary.click()
        expect(disclosure.locator('li').first).not_to_be_visible()


# @template manual/examples.html::example
# @template manual/examples.html::option
# @template manual/content/permissions.html::scenario
# @template manual/content/permissions.html::result
@pytest.mark.e2e
def test_manual_examples_work_across_chapter_navigation(get_user):
    visitor = get_user(Users.ANONYMOUS)
    visitor.go(SitePage(url="/manual/"))
    content = visitor.locate('[data-role="manual-content"]')
    page_repair = content.locator("#cedar-repair-page")
    expect(visitor.locate("#manual-page")).to_have_attribute("initialized", "")
    page_repair.check()
    content.locator('label[for="example-category"]').click()
    expect(content.locator("[data-cedar-open-count]")).to_have_text("0 open")
    content.locator('label[for="example-maintenance"]').click()
    expect(content.get_by_text("Replace the air filter")).to_be_visible()
    expect(content.locator("#cedar-repair-project")).to_be_checked()
    expect(content.get_by_text("Renew the lease")).to_be_hidden()

    content.get_by_role("button", name="Next: Quickstart").click()
    expect(content.get_by_text("P-1842")).to_be_visible()
    content.locator('label[for="example-document"]').click()
    expect(content.get_by_text("Care instructions for Pepper")).to_be_visible()
    content.locator('label[for="example-tasks"]').click()
    expect(content.get_by_text("Clinic intake form.pdf")).to_be_visible()
    vet = content.get_by_role("checkbox", name="Annual vet checkup")
    vet.check()
    expect(vet).to_be_checked()
    content.locator('label[for="example-files"]').click()
    expect(content.get_by_text("Pepper’s pedigree.pdf")).to_be_visible()

    content.get_by_role("button", name="Next: Notes & Documents").click()
    expect(content.get_by_role("heading", name="Note, document, or file?")).to_be_visible()
    pdf_example = content.locator("[data-manual-example]")
    pdf_results = pdf_example.locator("[data-manual-panel]:visible dd")
    expect(pdf_results).to_have_text(["Original PDF", "No matching file"])
    pdf_example.locator('label[for="example-extract"]').click()
    expect(pdf_results).to_have_text(["PDF and extracted text", "No matching file"])
    pdf_example.locator('label[for="example-index"]').click()
    expect(pdf_results).to_have_text(["PDF and extracted text", "Clinic intake form.pdf"])

    visitor.locate('nav[aria-label="Manual sections"] button[data-section="permissions"]').click()
    practice = content.locator('[data-result="practice"]')
    payment = content.locator('[data-result="payment"]')
    expect(practice).to_have_text("View")
    expect(payment).to_have_text("Hidden")
    expect(content.get_by_role("row", name="Lease payment Edit Hidden")).to_be_visible()
    content.get_by_role("checkbox", name="Limit the payment form to Parents").uncheck()
    expect(payment).to_have_text("View")
    content.get_by_role("checkbox", name="Assign driving practice to Riley").check()
    content.get_by_role("checkbox", name="Let Riley view the car page").uncheck()
    expect(practice).to_have_text("Edit")
    expect(payment).to_have_text("Hidden")
    expect(content.get_by_role("status")).to_contain_text("view and edit")
    content.locator('label[for="example-restrictions"]').click()
    expect(content.locator('[data-result="car"]')).to_have_text("Hidden")
    content.get_by_role("checkbox", name="Include Riley in Drivers").check()
    expect(content.locator('[data-result="car"]')).to_have_text("View")
    content.get_by_role("checkbox", name="Let Riley view the Vehicles category").uncheck()
    expect(content.locator('[data-result="car"]')).to_have_text("Hidden")
    expect(content.locator('[data-result="bike"]')).to_have_text("Hidden")
    content.locator('label[for="example-publishing"]').click()
    listing = content.get_by_role("checkbox", name="Show it on the public homepage")
    listing.check()
    expect(content.locator('[data-result="directory"]')).to_have_text("Listed")
    content.get_by_role("checkbox", name="Publish the document").uncheck()
    expect(listing).not_to_be_checked()
    expect(listing).to_be_disabled()
    expect(content.locator('[data-result="link"]')).to_have_text("Hidden")


# @template manual/examples.html::example
# @template manual/examples.html::option
@pytest.mark.e2e
def test_manual_garden_form_and_repeat_rules(get_user):
    visitor = get_user(Users.ANONYMOUS)
    visitor.go(SitePage(url="/manual/forms"))
    expect(visitor.locate("#manual-page")).to_have_attribute("initialized", "")
    content = visitor.locate('[data-role="manual-content"]')
    expect(content.get_by_text("Cherry tomatoes", exact=True)).to_be_visible()
    content.locator('label[for="example-visit"]').click()
    picked = content.get_by_role("checkbox", name="Picked produce")
    baskets = content.get_by_label("Baskets picked")
    preview = content.locator("[data-garden-preview]")
    expect(baskets).to_be_hidden()
    expect(preview).to_have_text("Picked produce: No")
    picked.check()
    baskets.fill("4")
    expect(preview).to_have_text("Picked produce: Yes · 4 baskets")
    content.locator('label[for="example-bed"]').click()
    expect(baskets).to_be_hidden()
    content.locator('label[for="example-visit"]').click()
    expect(baskets).to_have_value("4")
    picked.uncheck()
    expect(baskets).to_be_hidden()
    expect(preview).to_have_text("Picked produce: No")

    content.get_by_role("button", name="Next: Tasks").click()
    dates = content.locator("[data-manual-panel]:visible dd")
    monday = "Next due Monday, June 8"
    expect(dates).to_have_text([monday, "Next due Wednesday, June 10"])
    content.locator('label[for="example-on-time"]').click()
    expect(dates).to_have_text([monday, monday])


# @template manual/examples.html::example
# @template manual/examples.html::option
@pytest.mark.e2e
def test_manual_facets_and_combined_filter_conditions(get_user):
    visitor = get_user(Users.ANONYMOUS)
    visitor.go(SitePage(url="/manual/search"))
    expect(visitor.locate("#manual-page")).to_have_attribute("initialized", "")
    example = visitor.locate("[data-manual-example]")
    count = example.get_by_role("status")
    expect(count).to_have_text("3 matches")
    example.get_by_role("checkbox", name="Files").check()
    expect(count).to_have_text("1 match")
    expect(example.get_by_role("listitem")).to_have_count(1)
    expect(example.get_by_role("listitem")).to_contain_text("First tomatoes.jpg")
    example.get_by_role("checkbox", name="Pages").check()
    expect(count).to_have_text("2 matches")
    example.get_by_role("button", name="All", exact=True).click()
    expect(count).to_have_text("3 matches")

    example.locator('label[for="example-beds"]').click()
    available = example.get_by_role("checkbox", name="Available")
    sunny = example.get_by_role("checkbox", name="Full sun")
    beds = example.get_by_role("rowheader")
    expect(count).to_have_text("4 matches")
    available.check()
    expect(beds).to_have_text(["Bed 1", "Bed 2"])
    sunny.check()
    expect(beds).to_have_text(["Bed 2"])
    expect(count).to_have_text("1 match")
    available.uncheck()
    expect(beds).to_have_text(["Bed 2", "Bed 4"])


# @template manual/examples.html::example
# @template manual/examples.html::option
# @template manual/examples.html::choice_group
@pytest.mark.e2e
def test_manual_book_swap_document_edits_and_form_draft(get_user):
    visitor = get_user(Users.ANONYMOUS)
    visitor.go(SitePage(url="/manual/collaboration"))
    expect(visitor.locate("#manual-page")).to_have_attribute("initialized", "")
    example = visitor.locate("[data-manual-example]")
    note = example.get_by_role("status")
    expect(note.get_by_text("We’re in Room 3.")).to_be_visible()
    directions = note.get_by_text("Use the garden entrance.")
    expect(directions).to_be_hidden()
    example.get_by_role("checkbox", name="Ben adds directions").check()
    expect(directions).to_be_visible()
    expect(note.get_by_text("We’re in Room 3.")).to_be_visible()

    example.locator('label[for="example-start-time"]').click()
    ava = example.locator("[data-time-ava]")
    local = example.locator("[data-time-local]")
    saved = example.locator("[data-time-saved]")
    expect(ava).to_have_text("9:30 am · Draft")
    expect(local).to_have_text("10:00 am")
    draft = example.get_by_role("checkbox", name="Ben has an unsaved draft of 10:30 am")
    draft.check()
    expect(local).to_have_text("10:30 am · Draft")
    expect(saved).to_have_text("10:00 am")
    example.get_by_role("checkbox", name="Ava saves 9:30 am").check()
    expect(ava).to_have_text("9:30 am")
    expect(saved).to_have_text("9:30 am")
    expect(local).to_have_text("10:30 am · Draft")
    expect(example.get_by_role("status")).to_contain_text("review both times")
    draft.uncheck()
    expect(local).to_have_text("9:30 am")


# @template manual/examples.html::choice_group
# @template manual/examples.html::example
@pytest.mark.e2e
def test_manual_platform_and_flyer_choices_after_navigation(get_user):
    visitor = get_user(Users.ANONYMOUS)
    visitor.go(SitePage(url="/manual/collaboration"))
    expect(visitor.locate("#manual-page")).to_have_attribute("initialized", "")
    content = visitor.locate('[data-role="manual-content"]')
    content.get_by_role("button", name="Next: Installation").click()
    content.locator('nav a[href="#terminal"]').click()
    setup = content.locator("[data-manual-setup]")
    commands = setup.locator('[data-role="manual-command"]:visible')
    clone = commands.filter(has_text="git clone")
    expect(clone).to_have_count(2)
    setup.locator('label[for="example-windows"]').click()
    expect(clone).to_have_count(1)
    expect(commands.filter(has_text="gcloud.cmd auth login")).to_have_count(1)
    expect(commands.filter(has_text="secrets migrate")).to_have_count(1)
    expect(commands.filter(has_text="./setup.sh")).to_have_count(0)
    setup.locator('label[for="example-mac"]').click()
    expect(setup.get_by_role("heading", name="macOS", exact=True)).to_be_visible()
    expect(commands.filter(has_text="gcloud.cmd auth login")).to_have_count(0)
    expect(commands.filter(has_text="./setup.sh")).to_have_count(2)
    setup.locator('label[for="example-linux"]').click()
    expect(setup.get_by_role("heading", name="macOS", exact=True)).to_be_hidden()
    expect(setup.get_by_role("heading", name="Linux", exact=True)).to_be_visible()
    expect(clone).to_have_count(1)
    setup.locator('label[for="example-all"]').click()
    expect(clone).to_have_count(2)

    content.get_by_role("button", name="Next: Security").click()
    boundary = content.locator("[data-manual-example]")
    expect(boundary.locator('[data-boundary="core"] [data-boundary-state]')).to_have_text("Receives data")
    expect(boundary.locator('[data-boundary="ocr"] [data-boundary-state]')).to_have_text("Not used")
    boundary.get_by_role("checkbox", name="Extract text from an attached PDF (OCR)").check()
    expect(boundary.locator('[data-boundary="ocr"] [data-boundary-state]')).to_have_text("Receives data")
    boundary.get_by_role("checkbox", name="Publish the document or PDF via a public link").check()
    expect(boundary.locator('[data-boundary="public"] [data-boundary-state]')).to_have_text("Receives data")
    expect(boundary.get_by_role("status")).to_contain_text("Document AI")


# @template manual/examples.html::example
# @template manual/examples.html::option
# @template manual/macros.html::setup_commands
@pytest.mark.e2e
def test_manual_notification_timing_and_plan_review(get_user):
    visitor = get_user(Users.ANONYMOUS)
    visitor.go(SitePage(url="/manual/personalization"))
    expect(visitor.locate("#manual-page")).to_have_attribute("initialized", "")
    content = visitor.locate('[data-role="manual-content"]')
    example = content.locator("[data-manual-example]")
    delivery = example.locator("[data-delivery-time]")
    active = example.get_by_role("checkbox", name="I’m already active in Lagniappe (or already saw it) at 4:02 pm")
    expect(delivery).to_have_text("Friday, 4:05 pm")
    active.check()
    expect(delivery).to_have_text("Skipped")
    example.locator('input[value="soon"]').press("ArrowRight")
    expect(delivery).to_have_text("Saturday, 8:00 am")
    expect(example.locator("[data-reason]")).to_contain_text("Still included")
    example.locator('input[value="digest"]').press("ArrowRight")
    expect(delivery).to_have_text("No notification email")
    icons = content.locator("details").filter(has_text="Apply new icons")
    icons.locator("summary").press("Enter")
    expect(icons.locator('[data-role="manual-command"]')).to_have_text(
        [r".\setup.cmd update", "./setup.sh update"]
    )

    content.get_by_role("button", name="Next: Data & Backups").click()
    expect(content.get_by_role("heading", name="Which tool fits the job?")).to_be_visible()

    content.get_by_role("button", name="Next: AI Integration").click()
    expect(example.get_by_text("May 12 at 3 pm")).to_be_visible()
    example.locator('label[for="example-proposal"]').click()
    message = example.get_by_role("status")
    expect(message).to_contain_text("Execute Proposal")
    auto = example.get_by_role("checkbox", name="Run safe changes automatically")
    delete = example.get_by_role("checkbox", name="Also delete an old reminder")
    auto.check()
    expect(message).to_contain_text("run automatically")
    expect(example.locator("[data-plan-badge]")).to_have_text("Auto-run eligible")
    delete.check()
    expect(example.locator("[data-plan-delete]")).to_be_visible()
    expect(example.locator("[data-plan-badge]")).to_have_text("Needs review")
    expect(message).to_contain_text("pauses automatic execution")
    auto.uncheck()
    expect(message).to_contain_text("Automatic execution is off")
    delete.uncheck()
    expect(example.locator("[data-plan-delete]")).to_be_hidden()
    expect(message).to_contain_text("Execute Proposal")


# @template manual/macros.html::disclosure
# @template manual/examples.html::example
@pytest.mark.e2e
def test_manual_sample_connections_and_file_processing(get_user):
    visitor = get_user(Users.ANONYMOUS)
    visitor.go(SitePage(url="/manual/mcp"))
    expect(visitor.locate("#manual-page")).to_have_attribute("initialized", "")
    content = visitor.locate('[data-role="manual-content"]')
    expect(content.locator('[data-role="external-ai-generic-details"]')).to_be_visible()
    codex = content.locator('[data-role="external-ai-codex-setup"]')
    commands = codex.locator('[data-role="manual-command"]')
    expect(commands.first).to_be_hidden()
    codex.locator("summary").press("Space")
    expect(commands.first).to_be_visible()
    expect(commands.first).to_contain_text("https://MCP-ENDPOINT/mcp")
    expect(commands.last).to_have_text("codex mcp login lagniappe-remote")

    content.get_by_role("button", name="Next: Under the Hood").click()
    expect(content.get_by_role("heading", name="What it’s built with")).to_be_visible()
