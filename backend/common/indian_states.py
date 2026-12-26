"""Official Indian states and union territories with 2-digit GST state codes."""

# 28 States + 8 Union Territories (36 total).
# Note: code 25 (Daman and Diu) merged into 26, and code 28 was replaced by 36/37.
INDIAN_STATES_AND_UTS = (
    ('35', 'Andaman and Nicobar Islands'),
    ('37', 'Andhra Pradesh'),
    ('12', 'Arunachal Pradesh'),
    ('18', 'Assam'),
    ('10', 'Bihar'),
    ('04', 'Chandigarh'),
    ('22', 'Chhattisgarh'),
    ('26', 'Dadra and Nagar Haveli and Daman and Diu'),
    ('07', 'Delhi'),
    ('30', 'Goa'),
    ('24', 'Gujarat'),
    ('06', 'Haryana'),
    ('02', 'Himachal Pradesh'),
    ('01', 'Jammu and Kashmir'),
    ('20', 'Jharkhand'),
    ('29', 'Karnataka'),
    ('32', 'Kerala'),
    ('38', 'Ladakh'),
    ('31', 'Lakshadweep'),
    ('23', 'Madhya Pradesh'),
    ('27', 'Maharashtra'),
    ('14', 'Manipur'),
    ('17', 'Meghalaya'),
    ('15', 'Mizoram'),
    ('13', 'Nagaland'),
    ('21', 'Odisha'),
    ('34', 'Puducherry'),
    ('03', 'Punjab'),
    ('08', 'Rajasthan'),
    ('11', 'Sikkim'),
    ('33', 'Tamil Nadu'),
    ('36', 'Telangana'),
    ('16', 'Tripura'),
    ('09', 'Uttar Pradesh'),
    ('05', 'Uttarakhand'),
    ('19', 'West Bengal'),
)


def normalize_state_name(value):
    """Trim, collapse internal whitespace, and lowercase a state value."""
    return ' '.join((value or '').strip().lower().split())


_CODE_TO_NAME = {code: name for code, name in INDIAN_STATES_AND_UTS}
_NORMALIZED_NAME_TO_CODE = {
    normalize_state_name(name): code for code, name in INDIAN_STATES_AND_UTS
}


def get_gst_state_code(value):
    """Return the official 2-digit GST state code for a state name or code, else ``None``."""
    cleaned = (value or '').strip()
    if not cleaned:
        return None
    if cleaned in _CODE_TO_NAME:
        return cleaned
    return _NORMALIZED_NAME_TO_CODE.get(normalize_state_name(cleaned))


def get_canonical_state_name(value):
    """Return the canonical full Indian state/UT name for a name or GST code, else ``None``."""
    code = get_gst_state_code(value)
    return _CODE_TO_NAME.get(code) if code else None
