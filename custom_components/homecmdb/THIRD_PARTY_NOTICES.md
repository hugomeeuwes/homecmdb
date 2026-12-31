# Third-party notices

HomeCMDB itself is released under the MIT license (see `LICENSE` in the repository). It ships the work of others listed below, each under its own license. The license texts are in `frontend/vendor/`.

| Work | Used for | License | Text |
| --- | --- | --- | --- |
| [Cytoscape.js](https://js.cytoscape.org/) 3.35.1, © The Cytoscape Consortium | Network map. The unmodified file `cytoscape.esm.min.js` | MIT | `cytoscape.LICENSE` |
| [heap.js](https://github.com/qiao/heap.js), by Xueqiao Xu | Part of the Cytoscape.js file | MIT | `heap.LICENSE` |
| [Lodash](https://lodash.com/), © OpenJS Foundation and other contributors; based on Underscore.js, © Jeremy Ashkenas, DocumentCloud and Investigative Reporters & Editors | Parts of it are in the Cytoscape.js file | MIT | `lodash.LICENSE` |
| Spring function adapted from Framer.js, © Koen Bok | Part of the Cytoscape.js file | MIT | Notice inside that file |
| [Material Design Icons](https://pictogrammers.com/library/mdi/) 7.4.47, by the Pictogrammers | Icons on the network map. `mdi-icons.js` holds a selection; the shapes are unchanged | Apache 2.0 (Pictogrammers Free License) | `mdi.LICENSE`, `Apache-2.0.txt` |
| [DSMR info](https://github.com/energietransitie/dsmr-info), by the Research group Energy Transition, Windesheim University of Applied Sciences | Make and model of Dutch smart meters, in `energy_meters.py`. Converted from CSV to a Python table; for duplicate codes the first row was kept | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | Link |

## Data services

These are not shipped with HomeCMDB. It asks them for data only when you switch on the module that uses them (all off by default).

| Service | Used for | Terms |
| --- | --- | --- |
| [National Vulnerability Database](https://nvd.nist.gov/) (NIST) | Vulnerabilities and product names (CPE) | [Terms of use](https://nvd.nist.gov/developers/terms-of-use). This product uses the NVD API but is not endorsed or certified by the NVD. |
| [CISA Known Exploited Vulnerabilities](https://www.cisa.gov/known-exploited-vulnerabilities-catalog) | Which vulnerabilities are actively exploited | [CC0](https://www.cisa.gov/sites/default/files/licenses/kev/license.txt) |
| [EPSS](https://www.first.org/epss) by FIRST | Chance that a vulnerability is exploited | Free to use, with attribution to FIRST |
| [endoflife.date](https://endoflife.date/) | End of support of software and systems | [MIT](https://github.com/endoflife-date/endoflife.date/) |

## Sources of knowledge

These projects are not part of HomeCMDB. They were consulted to learn how the web interface of TP-Link Easy Smart switches works (page names, field names, login codes and sessions). Thanks to their authors.

| Project | License |
| --- | --- |
| [essstat](https://github.com/psmode/essstat) | GPL-3.0 |
| [hass_tplink_easy_smart](https://github.com/vmakeev/hass_tplink_easy_smart) | MIT |
| [tplink-easysmart-mcp](https://github.com/ebenezer-isaac/tplink-easysmart-mcp) | MIT |

Product and company names in HomeCMDB belong to their owners. They only say which products it works with; HomeCMDB is not affiliated with or endorsed by them.
