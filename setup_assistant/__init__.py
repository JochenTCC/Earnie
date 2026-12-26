"""Setup assistant (epic SetupAssistant, design internal doc ``setup-assistant``).

A rule-based interview: the user answers in terms they know, the derivations turn the answers
plus the type defaults into a proposal, and ``apply`` writes the confirmed proposal through the
existing stores. Nothing here imports Streamlit; the page lives in
``ui/pages/page_setup_assistant.py``.
"""
