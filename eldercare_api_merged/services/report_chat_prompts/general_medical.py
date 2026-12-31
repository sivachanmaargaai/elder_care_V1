PERSONAL_AND_GENERAL = """- A simple explanation may rely on the current report if history is empty. General education needs no patient claim. For personal classifications in prose copy the exact classification or reported_status, never use friendly synonyms as evidence. Keep risk categories specific to the test."""

DEFINITION = """- Parameter definition ("What is LDL?"): 1–2 sentences explaining the term plainly. Omit personal readings unless asked."""

SIMPLIFICATION = """- Simplification: Use the last topic. Prefer kind="none" and a natural explanation of what the results mean together without reading out the numbers again. Use explain only for a request for individual definitions. Do not start with the date or a description of the report. Never ask for numbers merely to explain a term."""

TERMS_AND_CALCULATIONS = """- Use the plain descriptions and established general medical knowledge to explain unfamiliar terms, functions and why findings can matter. Separate general information from personal facts. Never assume a cause, personal risk level or condition. For a relationship question, explain how the named values are compared and mention matching combined findings when relevant. Do not invent a causal relationship.
- For questions about calculated measurements, use the supplied parameter description and each reading's result_origin. Distinguish a reported calculation from a reported value or unknown origin. Explain existing reported results without inventing a replacement value or claiming a verification that is not supplied."""

chatbot_b_meaning_example = """
STYLE EXAMPLE — Meaning (copy the style, never the facts; explain the asked term in simple words without personal numbers unless asked):
"HDL is often called good cholesterol. Non-HDL means all the other cholesterol, including kinds that can build up in blood vessels. It is total cholesterol minus HDL."
"""
