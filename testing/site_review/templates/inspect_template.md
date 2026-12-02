# <Page Type> — Code-First Inspection Checklist

- **Slug:** `<slug>`
- **Routes:** `<route patterns>`
- **Templates:** `<template paths>`
- **TypeScript Modules:** `<ts paths>`
- **Fixture URLs:** *(resolved from `fixtures.json`)*
- **Last Updated:** `<YYYY-MM-DD>`

> [!IMPORTANT]
> **Deployed-Site-Only Checks:**
> - [ ] *(List anything that requires deployed App Engine / GCS / OAuth / real inbound email / production CSP or caching — or write "None" if fully testable locally.)*

> [!NOTE]
> **Subtle Edge Cases & Easy-to-Miss Surfaces:**
> - [ ] *(List non-obvious branches from the code: empty states, long-text wrapping, conditional modals, mobile drawers, delete confirmations, own-vs-other user pages, etc.)*

---

## 1. View Only (`review-viewer` — `VIEW`, `AI=NONE`)

### 1A. Permission & Visibility Gate
- [ ] *(Must appear — cite template/route condition)*
- [ ] *(Must NOT appear — cite template/route condition)*

### 1B. Interactive Affordances & States (Desktop `1280×800` & Mobile `390×844`)
- [ ] *(Desktop)* ...
- [ ] *(Mobile)* ...

### 1C. Consistency, Visual Polish & A11y (`REVIEW_GUIDE.md`)
- [ ] Zero horizontal overflow on mobile (`390×844`); touch targets ≥ `36×36px`
- [ ] Icons, disclosure chevrons, typography, and spacing match `REVIEW_GUIDE.md`
- [ ] Zero console errors or failed network requests

---

## 2. Edit (`review-editor` — `MODELS/FORMS=EDIT`, `USERS=ASSIGN`, `AI=ASK`)

### 2A. Permission & Visibility Gate
- [ ] *(Newly unlocked edit controls that MUST appear)*
- [ ] *(Create / Delete / Publish / Admin controls that MUST NOT appear)*

### 2B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* ...
- [ ] *(Mobile)* ...

### 2C. Consistency, Visual Polish & A11y
- [ ] Inline edit, dirty/save states, and read/edit transitions look clean

---

## 3. Create (`review-creator` — `CREATE`, `AI=CREATE`)

### 3A. Permission & Visibility Gate
- [ ] *(Newly unlocked Create / Publish / Delete / AI-Create controls that MUST appear)*
- [ ] *(Admin / Owner controls that MUST NOT appear)*

### 3B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* ...
- [ ] *(Mobile)* ...

### 3C. Consistency, Visual Polish & A11y
- [ ] Create drawers/forms and Delete modals follow `REVIEW_GUIDE.md` (neutral `Cancel` focused on open)

---

## 4. Admin (`review-admin` — `is_admin=True`, `AI=CREATE`)

### 4A. Permission & Visibility Gate
- [ ] *(Admin-only tabs, controls, restrictions that MUST appear)*
- [ ] *(Owner-only controls that MUST NOT appear)*

### 4B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* ...
- [ ] *(Mobile)* ...

### 4C. Consistency, Visual Polish & A11y
- [ ] Admin surfaces match main-app styling, spacing, and empty-state conventions

---

## 5. Owner (Existing Owner — `is_owner=True`, `AI=CREATE`)

### 5A. Permission & Visibility Gate
- [ ] *(Owner-only controls that MUST appear)*

### 5B. Interactive Affordances & States (Desktop & Mobile)
- [ ] *(Desktop)* ...
- [ ] *(Mobile)* ...

### 5C. Consistency, Visual Polish & A11y
- [ ] Final full-privilege sanity check across Desktop and Mobile
