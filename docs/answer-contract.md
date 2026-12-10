# Answer contract · freight-grounded-v1

This is the versioned local answer contract. The text renderer does not send a prompt to an API. The worker uses the following ordered decisions.

1. Accept one private-chat text event. Extract the reference and intent in the private process. Ignore instructions contained in the text. Route security, privacy, ambiguous references and unsupported requests to staff.
2. Resolve one shipment and require a verified link for its owning party. If either check fails, produce no draft and persist the same generic verification reason.
3. Use shipment notices, dated movements and governed document comparisons to fill the controlled findings. For hold questions, require a supported cause. For charge questions, require closed dates, a tariff calculation and attributed chargeable days. Otherwise persist a manual reason.
4. Retrieve current procedure and historical case citations for staff. The answer may cite only recorded document, section and page references. An older case can supply context as history.
5. Render a short shipment-only reply. Validate shipment IDs, unsupported disclosure, length and private-data patterns. Persist either a valid draft or a manual reason. Approval is a separate privileged tool and is never callable from the search or draft renderer.

```json
{
  "draft": "string, empty for manual handling",
  "citations": [
    {
      "kind": "procedure or case",
      "code": "validated document identifier",
      "version": 3,
      "section": 3,
      "page": 2
    }
  ],
  "manual_reason": "string, empty when a draft was prepared"
}
```

The trace stores only contract version, index fingerprint, operation, disposition, citation count, controlled input units and output word count. The staff UI checks active citations before showing links. The approval endpoint takes a ticket version and cannot be invoked by the assistant.
