HOW TO REVIEW (read once, about 3 minutes)

WHY: we check a random sample of the graph's links by hand. Your verdicts give the accuracy number (with a margin of error) that we report. About 1 in 5 rows is also given to a second teammate, so we can measure how much reviewers agree.

GENERAL RULES
1. Work only in the yellow columns. Pick a value from the dropdown. Add a short note whenever you pick "no" or "unsure".
2. Judge each row on its own. Some rows are links the system REJECTED, mixed in on purpose, and you are not told which. Don't guess what the system thinks.
3. Don't compare answers with teammates until everyone has sent their file back.
4. If a page won't load, or you can't decide in about 1 minute, pick "unsure" and write why.
5. Plan on about 2 hours total. You can stop and continue later.

TAB "Canada links": is the Canadian device group the same kind of device as the FDA product code?
- Read both names. Ignore word order, punctuation and abbreviations.
- Check the specialty. The first 2 digits of the Canadian code match FDA's panels: 73 anesthesiology, 74 cardiovascular, 78 gastro/urology, 79 general/plastic surgery, 80 general hospital, 84 neurology, 85 OB/GYN, 86 ophthalmic, 87 orthopedic, 90 radiology. A mismatch (e.g. 84 "skull clamp" vs an FDA pathology-software code) is a strong "no".
- If unsure, open "FDA definition".
- yes = same kind of device, even if worded differently. no = different devices. unsure = one is clearly broader than the other, or you can't tell.

TAB "Canada incidents": does Health Canada's own public record match the row?
- Open "Where to check" (Health Canada's incident search). Search by the device/trade name and narrow the date range around the receipt date.
- yes = you found the incident and the date, severity, device and problems match. no = found, but something differs (say what in notes). not found = you searched and it isn't there. unsure = several candidates, can't tell which.

TAB "Open Payments": three separate checks per row.
- payment_ok: open "CMS record". Do the manufacturer, amount and date match the row?
- device_ok: open "AccessGUDID". Is it the device named on the payment? Does its product code appear in "Product code(s) in our graph"? This is prefilled "n/a" when the row has no device ID.
- trial_ok: open "ClinicalTrials.gov". Is this trial the study named on the payment (same device/topic/sponsor)? This is prefilled "n/a" when there is no trial ID.

TAB "Cybersecurity": is the product named in the security advisory this kind of FDA device?
- Read the vendor and product, then the linked FDA code's device name.
- Open "Advisory page" to see what the product is.
- If still unclear, use "Search AccessGUDID" to see how the FDA lists that product.
- yes = the product is that kind of device. no = it is a different kind of device, or not a device (e.g. a PC application, a library or a server). unsure = it's plausible but you can't confirm.

TAB "Abbott numbers": is the number exactly what Abbott's report prints?
- Open "Open the report" (Abbott's public PDF). Go to the PDF page shown: use the page number in your PDF viewer, not the number printed in the page footer.
- Find the table, the model/row and the quantity (e.g. "survival at 3 years", "Registered US Implants").
- yes = "Value to check" is exactly what is printed. no = a different number is printed (write the printed number in notes). unsure = you can't find the row or column.
- Some values are deliberately wrong, so check every digit.

TAB "Abbott device links": is the FDA device record this Abbott model?
- Open "AccessGUDID". Compare its company (St. Jude Medical or Abbott) and model/catalogue number with "Abbott model".
- yes = same model (leads may add a length, e.g. 1688TC/52). no = a different model or company. unsure = you can't tell.

TAB "Canada device fault": is the derived label right for these investigation codes?
- Read the conclusion code(s) and finding code(s). The label means:
  device_caused = the cause was traced to the device (design, component, manufacturing, labelling, software, or end of life).
  not_device_caused = the cause was traced elsewhere (user, patient, other device), or no device problem was confirmed (D14 together with finding C1902).
  falsified_device = D13, a counterfeit: the device was not made by the manufacturer it names, so it is neither a fault of that manufacturer's device nor a cause traced elsewhere.
  known_inherent_risk = D12, a known risk of the device that is not a malfunction.
  unknown = cause not established, investigation pending, no fitting code, or D14 without C1902.
- With several codes: device_caused beats falsified_device, which beats known_inherent_risk, which beats not_device_caused, which beats unknown.
- yes = the label follows from the codes. no = it doesn't (say which label it should be). Write in notes if you disagree with the rule itself rather than this row.

WHEN DONE: save the file, keeping the name review_<YourName>.xlsx, and send it back to Prabhjot. Opening it in Google Sheets is fine: download it again as .xlsx before sending.
