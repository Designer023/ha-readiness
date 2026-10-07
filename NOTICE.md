# Third-party notices

Readiness is released under the MIT licence (see `LICENSE`). It includes, or uses at runtime, the following.

## Lit

`custom_components/readiness/frontend/lit-core.min.js` is an unmodified copy of [Lit](https://lit.dev) 3 (the `lit-core` bundle), used by the sidebar panel. It is distributed under the BSD 3-Clause licence:

```
BSD 3-Clause License

Copyright (c) The Lit Project Contributors.
Copyright (c) 2017 Google LLC. All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice, this
   list of conditions and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.

3. Neither the name of the copyright holder nor the names of its
   contributors may be used to endorse or promote products derived from
   this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```

## Open Food Facts and Open Pet Food Facts

When you scan a product Readiness hasn't seen before, it looks the barcode up on
[Open Food Facts](https://world.openfoodfacts.org) (and, for pet food,
[Open Pet Food Facts](https://world.openpetfoodfacts.org)). Only the barcode is sent.
A short summary of the result (name, brand, pack size, energy, categories and an image
link) is kept in your Home Assistant.

- The database is available under the [Open Database License (ODbL)](https://opendatacommons.org/licenses/odbl/1-0/)
  and its contents under the [Database Contents License](https://opendatacommons.org/licenses/dbcl/1-0/).
- Product images are available under [Creative Commons Attribution-ShareAlike](https://creativecommons.org/licenses/by-sa/3.0/deed.en).
- The data is contributed by volunteers and comes with no guarantee that it is accurate or complete.

## Guidance sources

Default targets and wording are based on public guidance from Myndigheten för civilt
försvar (Sweden), DSB (Norway), Beredskabsstyrelsen (Denmark), 72 tuntia (Finland), the
European Commission, GOV.UK Prepare, GOV.UK flood guidance, local resilience forums
("Go in, stay in, tune in"), Ready.gov and Ofcom. Each source is linked in
`custom_components/readiness/data/profiles.json` and `data/plan_templates.json`.
None of these organisations endorses Readiness.

## Icons

The panel uses [Material Design Icons](https://pictogrammers.com/library/mdi/), provided by
Home Assistant's frontend (not bundled).
