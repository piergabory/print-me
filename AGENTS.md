# Project coding guidelines

Follow clean-code principles: use intention-revealing names, keep each unit
focused on one responsibility, eliminate duplication where useful, and prefer
explicit, straightforward control flow over clever abstractions.

For Python:

- Keep every line at or below 80 characters.
- Keep functions and methods under 20 lines, including the definition. Extract
  named helpers rather than packing statements together to meet the limit.
- Follow PEP 8 and use clear, descriptive names and small modules.
- Keep dependencies minimal, add tests for behavior and edge cases, and preserve
  privacy and security properties when changing the service.
- Never log or persist submissions, user identifiers, request bodies, or image
  data. Never print on real hardware in automated tests.
- Document non-obvious security decisions and deployment assumptions.
