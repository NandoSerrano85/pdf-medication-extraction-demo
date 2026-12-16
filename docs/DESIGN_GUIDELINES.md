# Design guidelines for the review screens

These are the rules the three screens follow, why each one exists, and how it is checked. They are short on purpose. A rule is here only if a published source supports it or a measurement on the real screens showed a problem.

The people using these screens are adjusters, nurses, and pharmacy or insurance staff. They are reading doses and dates, often quickly, and a misread value is the failure that matters.

## The rules

### 1. Drug names are shown as written, never restyled

- No CSS changes the case of text. Generic names are lowercase. Brand names start with a capital.
- Look-alike names use tall man letters from the published lists: predniSONE and prednisoLONE, hydrALAZINE and hydrOXYzine.
- A name is never cut off with an ellipsis.

Why: ISMP's guidelines say to write a generic name in "all lowercase letters (unless using tall man letters)" and to "display all medication names on one line". NIST GCR 15-996 says "Do not truncate information, such as drug names and patient names" (principle 192) and recommends tall man letters "where helpful at differentiating similar looking drug names" (principle 322). The ONC SAFER guide for order entry lists tall man lettering "throughout the EHR" as a recommended practice.

Before this rule, two places capitalized drug names with CSS, which would have turned "hydrOXYzine" into "HydrOXYzine" and made a generic look like a brand.

Where: `frontend/src/lib/tallMan.ts` holds the list. It is copied from the FDA Name Differentiation Project list (43 names) and ISMP's 2023 list of additional names (106 generic, 22 brand). Do not add a name from memory. Stored values and the CSV download keep the plain lowercase name, because tall man lettering is a display convention.

### 2. No text is smaller than 14px, and values are 16px

- Values a person checks (name, dose, frequency, date, prescriber) are at least 16px.
- Labels, notes and tags are at least 14px.
- No letter-spaced capitals for labels.

Why: no standard gives a pixel minimum. WCAG 2.2 has no minimum font size, only that text can be resized to 200 percent (1.4.4). The SAFER guide for system management asks that "font size is adequate to allow users to clearly distinguish alphanumeric data", and NISTIR 7804's review form asks whether "a heavy use of all uppercase letters on a screen" has been avoided. 14px and 16px are this project's own floor, chosen because a third to two thirds of the text on each screen measured below 14px before, and some of it below 12px.

### 3. Digits have equal width

`font-variant-numeric: tabular-nums` is set once for the whole page, so doses, dates, page numbers and counts line up and a digit does not shift its neighbors. There is always a space between a number and its unit ("10 mg").

Why: NIST GCR 15-996 asks for "sufficient space between the unit of measure and the associated parameter value to avoid reading errors" (principle 283) and aligned columns of numbers (principle 327). The space between number and unit comes from the normalizer, not the screen.

### 4. Each color has one job

| Color | Job | Never used for |
|---|---|---|
| Rosewood `#A36361`, and its darker shade `#874C4A` under white button text | Things you can click: buttons, links, page chips, the selected item | Status |
| Sand `#EECC8C` | Needs attention | Decoration |
| Mint `#BDD1C5` | Confirmed or met | Decoration |
| Clear red `#B3261E` | Errors, "Marked wrong", the one destructive button | Ordinary actions |
| Sage `#9EABA2` | The packet list | Status |
| Warm neutrals | Everything else, including fixed notices | |

- A status is always written in words as well as colored. "Needs your attention" is a label, not just a sand edge.
- Things you can click look different from status labels: a page chip has a border and an underline, a status pill has neither.

Why: NISTIR 7804 describes "appropriate color coding of information (e.g., red reserved for errors, yellow for alerts and warnings)" and its review form asks "Is color used in conjunction with another redundant cue?". NIST GCR 15-996 says to "use alarm-related colors (e.g., red and yellow) only for critical, urgent indications" (principle 261). WCAG 2.2 requires that "color is not used as the only visual means of conveying information" (1.4.1). The SAFER guides say the same about color needing a second cue.

Before this rule, mint and peach were also used as decorative top borders on cards, and the fixed "synthetic data" notice was tinted in the "confirmed" green.

### 5. Contrast

Every text and background pair meets WCAG 2.2 AA (4.5:1 for normal text, 1.4.3). Measured on the rendered screens, not on the token list.

Buttons go further. NIST GCR 15-996 recommends at least 6:1 (principle 263). White on rosewood itself is 4.65:1, so buttons with white text use the darker shade `#874C4A` (`--action` in the stylesheet), which gives 6.6:1. Rosewood stays for rings, frames and borders, where no text sits on it.

### 6. A value and its place on the page stay together

- Clicking a value scrolls the highlighted words into the middle of the window, not just the page they are on.
- The selected medication has a rosewood ring, the same color as the highlight border. A flagged medication keeps its sand edge when it is selected.
- Zoom in, Zoom out and Fit width are written out as words.

### 7. What you type is shown as it will be saved

While a correction is typed, the line under the box says what it will be saved as. A numeric date is read month first, and "Will be saved as Mar 4, 2024" makes that visible before the save. The preview uses the same function as the save, so the two cannot disagree. Save and Cancel are visible buttons, and Enter and Esc do the same.

Why: WCAG 2.2 asks for "labels or instructions ... when content requires user input" (3.3.2).

### 8. A blocked item says how to unblock it

A medication held back from a hand-off list has a button that opens the exact value that is holding it back. A role that cannot change values gets the same button with wording that says it only shows the value. Controls a role cannot use are left out, not grayed out.

### 9. Anything that leaves the screen is recorded and confirmed

A download and a copy both reach the access log. A copy is logged first, and if the log entry cannot be saved nothing is copied. A line under the buttons keeps saying what was taken, for whom, when, and what was left out.

Text a person types, and text copied from the document to find it on the page, is sent in a request body, never in a URL, so it does not end up in a server or proxy log.

## What is checked automatically

`frontend/src/styles.test.ts` runs with the other frontend tests and fails if the stylesheet:

- sets any text below 14px,
- changes the case of text (`text-transform`),
- cuts text off with an ellipsis (`text-overflow`),
- stops using equal-width digits,
- puts white button text on a color with less than 6:1 contrast.

`frontend/src/lib/tallMan.test.ts` checks the size of the tall man list and that an entry only ever changes the case of a name, never its letters.

Contrast, target size (24px, WCAG 2.5.8) and sideways scrolling were measured in a browser on all three screens at 1366 by 768 and at phone width. Those are not in the test run.

## A note on the action color

Rosewood is a muted red, and red is also the error color. No source that was checked says an action button must not be red-toned. The nearest guidance is the rule above about keeping alarm colors for alarms. The two are told apart by saturation and by where they appear: the clear red is only on error text, "Marked wrong", and the one "Yes, start over" button.

If this ever causes hesitation in use, the button color is two values, `--action` and `--action-hover`, at the top of `frontend/src/styles.css`.

## Sources

- ISMP, Guidelines for Safe Electronic Communication of Medication Information, 2025. https://online.ecri.org/hubfs/ISMP/Resources/ISMP_Electronic_Guidelines.pdf
- FDA Name Differentiation Project. https://www.fda.gov/drugs/medication-errors-related-cder-regulated-drug-products/fda-name-differentiation-project
- ISMP, FDA and ISMP Lists of Look-Alike Drug Names with Recommended Tall Man (Mixed Case) Letters, 2023. https://online.ecri.org/hubfs/ISMP/Resources/ISMP_Look-Alike_Tallman_Letters.pdf
- NISTIR 7804, Technical Evaluation, Testing, and Validation of the Usability of Electronic Health Records, 2012. https://nvlpubs.nist.gov/nistpubs/ir/2012/NIST.IR.7804.pdf
- NIST GCR 15-996, Technical Basis for User Interface Design of Health IT, 2015. A contractor report, not NIST policy. https://nvlpubs.nist.gov/nistpubs/gcr/2015/NIST.GCR.15-996.pdf
- ONC SAFER Guides, 2025. https://healthit.gov/clinical-quality-and-safety/safer-guides
- W3C, Web Content Accessibility Guidelines 2.2. https://www.w3.org/TR/WCAG22/

These sources are guidance for full clinical record systems. This project is a demo on synthetic records and is not a medical device.
