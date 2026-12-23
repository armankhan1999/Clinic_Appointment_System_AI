"""Version 1 of the banned claims: superlatives, guarantees and testimonials, in English, Devanagari Hindi
and romanised Hindi. Each phrase maps to the rule key the editor explains. Matching is on whole words after
`normalise`, so "No. 1" is written here as "no 1"."""

from types import MappingProxyType
from typing import Final

VERSION: Final = "2026-12-23.1"

PHRASES: Final = MappingProxyType(
    {
        # Superlatives: a doctor may not claim to be better than others.
        "best cardiologist": "superlative",
        "best doctor": "superlative",
        "best surgeon": "superlative",
        "best in": "superlative",
        "no 1": "superlative",
        "number 1": "superlative",
        "number one": "superlative",
        "top doctor": "superlative",
        "leading expert": "superlative",
        "सर्वश्रेष्ठ": "superlative",
        "सबसे अच्छे": "superlative",
        "नंबर 1": "superlative",
        "नंबर वन": "superlative",
        "sabse accha": "superlative",
        "sabse achha": "superlative",
        "sabse ache": "superlative",
        "number ek": "superlative",
        # Guarantees: no outcome can be promised.
        "guaranteed cure": "guarantee",
        "guaranteed results": "guarantee",
        "cure guaranteed": "guarantee",
        "100 cure": "guarantee",
        "100 success": "guarantee",
        "permanent cure": "guarantee",
        "गारंटी": "guarantee",
        "पक्का इलाज": "guarantee",
        "100 इलाज": "guarantee",
        "guarantee se ilaaj": "guarantee",
        "pakka ilaaj": "guarantee",
        "pakka ilaj": "guarantee",
        # Testimonials: patients' praise is not allowed on a profile.
        "testimonial": "testimonial",
        "testimonials": "testimonial",
        "patients say": "testimonial",
        "my patients say": "testimonial",
        "a patient said": "testimonial",
        "thanks to dr": "testimonial",
        "मरीज़ों का कहना": "testimonial",
        "मरीजों का कहना": "testimonial",
        "marizon ka kehna": "testimonial",
        "mareezon ka kehna": "testimonial",
    }
)
