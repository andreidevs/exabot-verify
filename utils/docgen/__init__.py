"""Document generation package.

Ported from fperera123/sheerid (MIT License, Copyright (c) 2025 PastKing),
adapted for exabot-verify: cross-platform font resolution, regions module
shared with the SheerID organization lists, and a locale-aware package
orchestrator (``package``).

Modules:
    registry           University metadata: issuance models, seal requirements, colors.
    regions            SheerID organization lists for US/JP/IN.
    identity           StudentInfo generation consistent across documents.
    fonts              Cross-platform font resolution (bundled Noto Sans JP).
    jp_docs            Japanese enrollment/payment certificates and student ID.
    in_docs            Indian bonafide/marksheet/fee receipt and student ID.
    us_docs            US tuition receipt, transcript, ID card, enrollment letter.
    student_card       Generic university ID card renderer.
    barcode            Code39 barcode rendering.
    seal               University seal rendering (ink/embossed/foil).
    signature          Signature rendering.
    document_templates ID/email/term/tuition helpers backed by the registry.
    touchnet_receipt   TouchNet payment receipt (reportlab + Image XObjects).
    image_effects      Optional realism effects (noise, blur, paper texture).
    name_generator     Name/course/date helpers for document content.
"""