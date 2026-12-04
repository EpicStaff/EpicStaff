from django.core.validators import RegexValidator

# The realtime providers take the language as a lowercase two-letter code.
validate_iso_639_1_language = RegexValidator(
    r"^[a-z]{2}$",
    message="Language must be a lowercase ISO-639-1 code, e.g. 'en'.",
)
