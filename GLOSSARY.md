# IP Trace Enrichment

This context describes adding IP information to user-supplied trace text by combining public-address lookups with local network records.

## Language

**Trace text**:
Text supplied for enrichment, containing zero or more IP addresses on each line.

**Address annotation**:
Information associated with an IP address found in trace text, from public geolocation or a **Local network record**.

**Local network record**:
An IP network and its descriptive metadata, used to annotate matching addresses. Hostname and interface are common metadata fields.
