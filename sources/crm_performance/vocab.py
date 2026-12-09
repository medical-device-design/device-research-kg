"""Controlled vocabularies (SKOS) and the report-section -> device-type table.

Definitions are this project's own short wording (the report text is "All Rights Reserved").
"""

from __future__ import annotations

# failure mode slug -> (label, harmonised class, counts as device malfunction, parent mode or None)
FAILURE_MODES: dict[str, tuple[str, str, bool, str | None]] = {
    # pulse generators and monitors
    "electrical_component": ("Electrical component", "electrical_hardware", True, None),
    "electrical_interconnect": ("Electrical interconnect", "electrical_hardware", True, None),
    "battery": ("Battery", "battery", True, None),
    "high_voltage_capacitor": ("High voltage capacitor", "electrical_hardware", True, None),
    "software_firmware": ("Software/firmware", "software", True, None),
    "mechanical": ("Mechanical", "mechanical", True, None),
    "possible_early_battery_depletion": ("Possible early battery depletion", "battery", True, None),
    # leads
    "conductor_fracture": ("Conductor fracture", "lead_conductor", True, None),
    "insulation_breach": ("Insulation breach", "lead_insulation", True, None),
    "crimps_welds_bonds": ("Crimps, welds and bonds", "connection", True, None),
    "conductor_fracture.clavicular_crush": ("Conductor fracture: clavicular crush", "lead_conductor", True, "conductor_fracture"),
    "conductor_fracture.in_the_pocket": ("Conductor fracture: in the pocket", "lead_conductor", True, "conductor_fracture"),
    "conductor_fracture.intravascular": ("Conductor fracture: intravascular", "lead_conductor", True, "conductor_fracture"),
    "insulation_breach.lead_to_can_contact": ("Insulation breach: lead-to-can contact", "lead_insulation", True, "insulation_breach"),
    "insulation_breach.lead_to_lead_contact": ("Insulation breach: lead-to-lead contact", "lead_insulation", True, "insulation_breach"),
    "insulation_breach.clavicular_crush": ("Insulation breach: clavicular crush", "lead_insulation", True, "insulation_breach"),
    "insulation_breach.externalized_conductors": ("Insulation breach: externalized conductors", "lead_insulation", True, "insulation_breach"),
    "insulation_breach.other": ("Insulation breach: other", "lead_insulation", True, "insulation_breach"),
    # both
    "other": ("Other", "other", True, None),
    "extrinsic_factors": ("Extrinsic factors", "external_cause", False, None),
    "total": ("Total (reported aggregate)", "aggregate", False, None),
}  # fmt: skip

HARMONISED: dict[str, tuple[str, str]] = {
    "electrical_hardware": ("Electrical hardware", "Failure of an electronic component, interconnect or high-voltage part of the device."),
    "battery": ("Battery", "Battery failure or premature depletion (normal end-of-service depletion excluded)."),
    "software": ("Software / firmware", "Failure attributed to device software or firmware."),
    "mechanical": ("Mechanical", "Mechanical failure of the housing, header, connector or setscrew."),
    "lead_conductor": ("Lead conductor", "Fracture or discontinuity of a lead conductor."),
    "lead_insulation": ("Lead insulation", "Breach of lead insulation, including abrasion and externalized conductors."),
    "connection": ("Connection / joint", "Failure of a crimp, weld or bond inside a lead."),
    "external_cause": ("External cause", "Damage from causes outside the device (e.g. surgical or handling damage); reported but not a device malfunction."),
    "other": ("Other", "A device-related malfunction outside the other classes."),
    "aggregate": ("Aggregate", "The reported total over all categories; not a failure class."),
}  # fmt: skip

CLINICAL: dict[str, str] = {
    "cardiac_perforation": "Cardiac perforation",
    "conductor_fracture": "Conductor fracture",
    "lead_dislodgement": "Lead dislodgement",
    "failure_to_capture": "Failure to capture",
    "oversensing": "Oversensing",
    "failure_to_sense": "Failure to sense",
    "insulation_breach": "Insulation breach",
    "abnormal_pacing_impedance": "Abnormal pacing impedance",
    "abnormal_defibrillation_impedance": "Abnormal defibrillation impedance",
    "extracardiac_stimulation": "Extracardiac stimulation",
    "other": "Other",
    "total": "Total (reported aggregate)",
}

# report section (normalised: "Devices" suffix dropped, whitespace collapsed) -> (device type slug, label,
# chamber configuration or None)
SECTIONS: dict[str, tuple[str, str, str | None]] = {
    "Cardiac Resynchronization Therapy (CRT) ICDs": (
        "crt-d",
        "CRT defibrillator (CRT-D)",
        "biventricular (CRT)",
    ),
    "Cardiac Resynchronization Therapy (CRT) Pacemakers": (
        "crt-p",
        "CRT pacemaker (CRT-P)",
        "biventricular (CRT)",
    ),
    "Dual-Chamber Implantable Cardioverter Defibrillator (ICD)": (
        "icd-dual",
        "Dual-chamber ICD",
        "dual-chamber",
    ),
    "Single-Chamber Implantable Cardioverter Defibrillator (ICD)": (
        "icd-single",
        "Single-chamber ICD",
        "single-chamber",
    ),
    "Dual-Chamber Pacemakers": ("pacemaker-dual", "Dual-chamber pacemaker", "dual-chamber"),
    "Single-Chamber Pacemakers": ("pacemaker-single", "Single-chamber pacemaker", "single-chamber"),
    "Leadless Pacemakers": ("pacemaker-leadless", "Leadless pacemaker", None),
    "Single-Chamber Leadless Pacemakers": ("pacemaker-leadless", "Leadless pacemaker", "single-chamber"),
    "Implantable Cardiac Monitors (ICMs)": ("icm", "Implantable cardiac monitor", None),
    "Defibrillation Leads": ("lead-defibrillation", "Defibrillation lead", None),
    "Pacing Leads": ("lead-pacing", "Pacing lead", None),
    "Left-Heart Leads": ("lead-left-heart", "Left-heart (coronary sinus) lead", None),
}
DEVICE_TYPES = {slug: label for slug, label, _c in SECTIONS.values()}


def normalise_section(section: str) -> str:
    s = " ".join((section or "").split())
    return s[: -len(" Devices")] if s.endswith(" Devices") else s


def section_type(section: str) -> tuple[str, str, str | None] | None:
    return SECTIONS.get(normalise_section(section))
