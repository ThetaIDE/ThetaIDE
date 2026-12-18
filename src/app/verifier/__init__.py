"""The verifier: the one definition of a valid experiment config.

``language.py`` lists the core's settings and how components are named, ``components.py``
takes a component's settings from its manifest and profile, and ``verify.verify`` applies
both with the cross-setting checks. Launches, the desktop and tools all ask there; nothing
else decides whether a config is valid. The core reads ``language`` directly, so this
package imports nothing itself.
"""
