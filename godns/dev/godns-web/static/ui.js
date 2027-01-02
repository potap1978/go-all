// Reusable UI component kit (.gx-* / .ga-*), SVG charts, drawers, modals, typed confirmations,
// and ⌘K command palette for goDNS pro v1.1.0.
// Gravity UI Icons — Copyright (c) 2022 YANDEX LLC (MIT License).

import { t, getLang } from './i18n.js';

export const ICONS = {
  'arrow-down-to-line': '<path fill-rule="evenodd" d="M8.53 11.78a.75.75 0 0 1-1.06 0l-2.5-2.5a.75.75 0 0 1 1.06-1.06l1.22 1.22V1.75a.75.75 0 0 1 1.5 0v7.69l1.22-1.22a.75.75 0 1 1 1.06 1.06zM1.75 13.5a.75.75 0 0 0 0 1.5h12.5a.75.75 0 0 0 0-1.5z" clip-rule="evenodd"/>',
  'arrow-right-arrow-left': '<path fill-rule="evenodd" d="M13.78 3.72a.75.75 0 0 1 0 1.06l-3 3a.75.75 0 1 1-1.06-1.06L11.44 5H2.75a.75.75 0 1 1 0-1.5h8.69L9.72 1.78A.75.75 0 0 1 10.78.72zM2 11.75a.75.75 0 0 1 .22-.53l3-3a.75.75 0 1 1 1.06 1.06L4.56 11h8.69a.75.75 0 0 1 0 1.5H4.56l1.72 1.72a.75.75 0 1 1-1.06 1.06l-3-3a.75.75 0 0 1-.22-.53" clip-rule="evenodd"/>',
  'arrow-right-from-square': '<path fill-rule="evenodd" d="M14.78 7.47a.75.75 0 0 1 0 1.06l-2.5 2.5a.75.75 0 1 1-1.06-1.06l1.22-1.22H4.75a.75.75 0 0 1 0-1.5h7.69l-1.22-1.22a.75.75 0 0 1 1.06-1.06zM9.5 4.25a.75.75 0 0 1-1.5 0V4a1.5 1.5 0 0 0-1.5-1.5H4A1.5 1.5 0 0 0 2.5 4v8A1.5 1.5 0 0 0 4 13.5h2.5A1.5 1.5 0 0 0 8 12v-.25a.75.75 0 0 1 1.5 0V12a3 3 0 0 1-3 3H4a3 3 0 0 1-3-3V4a3 3 0 0 1 3-3h2.5a3 3 0 0 1 3 3z" clip-rule="evenodd"/>',
  'arrow-rotate-left': '<path fill-rule="evenodd" d="M8 1.5a6.5 6.5 0 1 1-6.445 7.348a.75.75 0 1 1 1.487-.194A5.001 5.001 0 1 0 4.43 4.5h1.32a.75.75 0 0 1 0 1.5h-3A.75.75 0 0 1 2 5.25v-3a.75.75 0 0 1 1.5 0v1.06A6.48 6.48 0 0 1 8 1.5" clip-rule="evenodd"/>',
  'arrow-rotate-right': '<path fill-rule="evenodd" d="M8 1.5a6.5 6.5 0 1 0 6.445 7.348a.75.75 0 1 0-1.487-.194A5.001 5.001 0 1 1 11.57 4.5h-1.32a.75.75 0 0 0 0 1.5h3a.75.75 0 0 0 .75-.75v-3a.75.75 0 0 0-1.5 0v1.06A6.48 6.48 0 0 0 8 1.5" clip-rule="evenodd"/>',
  'arrow-up-right-from-square': '<path fill-rule="evenodd" d="M10 1.5A.75.75 0 0 0 10 3h1.94L6.97 7.97a.75.75 0 0 0 1.06 1.06L13 4.06V6a.75.75 0 0 0 1.5 0V2.25a.75.75 0 0 0-.75-.75zM7.5 3.25a.75.75 0 0 0-.75-.75H4.5a3 3 0 0 0-3 3v6a3 3 0 0 0 3 3h6a3 3 0 0 0 3-3V9.25a.75.75 0 0 0-1.5 0v2.25a1.5 1.5 0 0 1-1.5 1.5h-6A1.5 1.5 0 0 1 3 11.5v-6A1.5 1.5 0 0 1 4.5 4h2.25a.75.75 0 0 0 .75-.75" clip-rule="evenodd"/>',
  ban: '<path fill-rule="evenodd" d="M11.323 12.383a5.5 5.5 0 0 1-7.706-7.706zm1.06-1.06L4.677 3.617a5.5 5.5 0 0 1 7.706 7.706M15 8A7 7 0 1 1 1 8a7 7 0 0 1 14 0" clip-rule="evenodd"/>',
  bars: '<path fill-rule="evenodd" d="M1.25 3.25A.75.75 0 0 1 2 2.5h12A.75.75 0 0 1 14 4H2a.75.75 0 0 1-.75-.75m0 4.75A.75.75 0 0 1 2 7.25h12a.75.75 0 0 1 0 1.5H2A.75.75 0 0 1 1.25 8M2 12a.75.75 0 0 0 0 1.5h12a.75.75 0 0 0 0-1.5z" clip-rule="evenodd"/>',
  'chart-column': '<path fill-rule="evenodd" d="M11.5 3.5h2a.5.5 0 0 1 .5.5v8a.5.5 0 0 1-.5.5h-2a.5.5 0 0 1-.5-.5V4a.5.5 0 0 1 .5-.5m-2.5 9a.5.5 0 0 0 .5-.5V7a.5.5 0 0 0-.5-.5H7a.5.5 0 0 0-.5.5v5a.5.5 0 0 0 .5.5zm-4.5 0A.5.5 0 0 0 5 12v-2a.5.5 0 0 0-.5-.5h-2a.5.5 0 0 0-.5.5v2a.5.5 0 0 0 .5.5zm-1 1.5h-1a2 2 0 0 1-2-2v-2a2 2 0 0 1 2-2h2q.26 0 .5.063V7a2 2 0 0 1 2-2h2q.26 0 .5.063V4a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2z" clip-rule="evenodd"/>',
  check: '<path fill-rule="evenodd" d="M13.488 3.43a.75.75 0 0 1 .081 1.058l-6 7a.75.75 0 0 1-1.1.042l-3.5-3.5A.75.75 0 0 1 4.03 6.97l2.928 2.927l5.473-6.385a.75.75 0 0 1 1.057-.081" clip-rule="evenodd"/>',
  'chevron-down': '<path fill-rule="evenodd" d="M2.97 5.47a.75.75 0 0 1 1.06 0L8 9.44l3.97-3.97a.75.75 0 1 1 1.06 1.06l-4.5 4.5a.75.75 0 0 1-1.06 0l-4.5-4.5a.75.75 0 0 1 0-1.06" clip-rule="evenodd"/>',
  'chevron-right': '<path fill-rule="evenodd" d="M5.47 13.03a.75.75 0 0 1 0-1.06L9.44 8L5.47 4.03a.75.75 0 0 1 1.06-1.06l4.5 4.5a.75.75 0 0 1 0 1.06l-4.5 4.5a.75.75 0 0 1-1.06 0" clip-rule="evenodd"/>',
  'chevron-up': '<path fill-rule="evenodd" d="M2.97 10.53a.75.75 0 0 1 0-1.06l4.5-4.5a.75.75 0 0 1 1.06 0l4.5 4.5a.75.75 0 1 1-1.06 1.06L8 6.56l-3.97 3.97a.75.75 0 0 1-1.06 0" clip-rule="evenodd"/>',
  'circle-check': '<path fill-rule="evenodd" d="M13.5 8a5.5 5.5 0 1 1-11 0a5.5 5.5 0 0 1 11 0M15 8A7 7 0 1 1 1 8a7 7 0 0 1 14 0m-3.9-1.55a.75.75 0 1 0-1.2-.9L7.419 8.858L6.03 7.47a.75.75 0 0 0-1.06 1.06l2 2a.75.75 0 0 0 1.13-.08z" clip-rule="evenodd"/>',
  'circle-check-fill': '<path fill-rule="evenodd" d="M8 15A7 7 0 1 0 8 1a7 7 0 0 0 0 14m3.1-8.55a.75.75 0 1 0-1.2-.9L7.419 8.858L6.03 7.47a.75.75 0 0 0-1.06 1.06l2 2a.75.75 0 0 0 1.13-.08z" clip-rule="evenodd"/>',
  'circle-exclamation': '<path fill-rule="evenodd" d="M8 13.5a5.5 5.5 0 1 0 0-11a5.5 5.5 0 0 0 0 11M8 15A7 7 0 1 0 8 1a7 7 0 0 0 0 14m1-4.5a1 1 0 1 1-2 0a1 1 0 0 1 2 0M8.75 5a.75.75 0 0 0-1.5 0v2.5a.75.75 0 0 0 1.5 0z" clip-rule="evenodd"/>',
  'circle-info': '<path fill-rule="evenodd" d="M8 13.5a5.5 5.5 0 1 0 0-11a5.5 5.5 0 0 0 0 11M8 15A7 7 0 1 0 8 1a7 7 0 0 0 0 14m1-9.5a1 1 0 1 1-2 0a1 1 0 0 1 2 0m-.25 3a.75.75 0 0 0-1.5 0V11a.75.75 0 0 0 1.5 0z" clip-rule="evenodd"/>',
  clock: '<path fill-rule="evenodd" d="M13.5 8a5.5 5.5 0 1 1-11 0a5.5 5.5 0 0 1 11 0M15 8A7 7 0 1 1 1 8a7 7 0 0 1 14 0M8.75 4.5a.75.75 0 0 0-1.5 0V8a.75.75 0 0 0 .3.6l2 1.5a.75.75 0 1 0 .9-1.2l-1.7-1.275z" clip-rule="evenodd"/>',
  code: '<path fill-rule="evenodd" d="M10.218 3.216a.75.75 0 0 0-1.436-.431l-3 10a.75.75 0 0 0 1.436.43zM4.53 4.97a.75.75 0 0 1 0 1.06L2.56 8l1.97 1.97a.75.75 0 0 1-1.06 1.06l-2.5-2.5a.75.75 0 0 1 0-1.06l2.5-2.5a.75.75 0 0 1 1.06 0m6.94 6.06a.75.75 0 0 1 0-1.06L13.44 8l-1.97-1.97a.75.75 0 0 1 1.06-1.06l2.5 2.5a.75.75 0 0 1 0 1.06l-2.5 2.5a.75.75 0 0 1-1.06 0" clip-rule="evenodd"/>',
  copy: '<path fill-rule="evenodd" d="M12 2.5H8A1.5 1.5 0 0 0 6.5 4v1H8a3 3 0 0 1 3 3v1.5h1A1.5 1.5 0 0 0 13.5 8V4A1.5 1.5 0 0 0 12 2.5M11 11h1a3 3 0 0 0 3-3V4a3 3 0 0 0-3-3H8a3 3 0 0 0-3 3v1H4a3 3 0 0 0-3 3v4a3 3 0 0 0 3 3h4a3 3 0 0 0 3-3zM4 6.5h4A1.5 1.5 0 0 1 9.5 8v4A1.5 1.5 0 0 1 8 13.5H4A1.5 1.5 0 0 1 2.5 12V8A1.5 1.5 0 0 1 4 6.5" clip-rule="evenodd"/>',
  database: '<path fill-rule="evenodd" d="M11.615 4.888c.814-.375.885-.714.885-.888s-.071-.513-.885-.888S9.538 2.5 8 2.5s-2.799.237-3.615.612C3.57 3.487 3.5 3.826 3.5 4s.071.513.885.888S6.462 5.5 8 5.5s2.799-.237 3.615-.612m.885 1.235C11.4 6.708 9.792 7 8 7s-3.4-.292-4.5-.877V8c0 .174.071.513.885.888S6.462 9.5 8 9.5s2.799-.237 3.615-.612c.814-.375.885-.714.885-.888zm0 4C11.4 10.708 9.792 11 8 11s-3.4-.293-4.5-.877V12c0 .174.071.513.885.887c.816.377 2.077.613 3.615.613s2.799-.236 3.615-.613c.814-.374.885-.713.885-.887zM14 4c0-2-2.686-3-6-3S2 2 2 4v8c0 2 2.686 3 6 3s6-1 6-3z" clip-rule="evenodd"/>',
  dice: '<path fill-rule="evenodd" d="M4 2.5A1.5 1.5 0 0 0 2.5 4v8A1.5 1.5 0 0 0 4 13.5h8a1.5 1.5 0 0 0 1.5-1.5V4A1.5 1.5 0 0 0 12 2.5zM1 4a3 3 0 0 1 3-3h8a3 3 0 0 1 3 3v8a3 3 0 0 1-3 3H4a3 3 0 0 1-3-3zm4.25 2.25a1 1 0 1 0 0-2 1 1 0 0 0 0 2m5.5 0a1 1 0 1 0 0-2 1 1 0 0 0 0 2M8 9a1 1 0 1 0 0-2 1 1 0 0 0 0 2m-2.75 2.75a1 1 0 1 0 0-2 1 1 0 0 0 0 2m5.5 0a1 1 0 1 0 0-2 1 1 0 0 0 0 2" clip-rule="evenodd"/>',
  display: '<path fill-rule="evenodd" d="M12 3H4a1.5 1.5 0 0 0-1.5 1.5v4A1.5 1.5 0 0 0 4 10h8a1.5 1.5 0 0 0 1.5-1.5v-4A1.5 1.5 0 0 0 12 3M4 1.5a3 3 0 0 0-3 3v4a3 3 0 0 0 3 3h3.25V13h-2.5a.75.75 0 0 0 0 1.5h6.5a.75.75 0 0 0 0-1.5h-2.5v-1.5H12a3 3 0 0 0 3-3v-4a3 3 0 0 0-3-3z" clip-rule="evenodd"/>',
  ellipsis: '<path fill-rule="evenodd" d="M3 9.5a1.5 1.5 0 1 0 0-3a1.5 1.5 0 0 0 0 3M9.5 8a1.5 1.5 0 1 1-3 0a1.5 1.5 0 0 1 3 0m5 0a1.5 1.5 0 1 1-3 0a1.5 1.5 0 0 1 3 0" clip-rule="evenodd"/>',
  eye: '<path fill-rule="evenodd" d="M1.87 8.515 1.641 8l.229-.515a6.708 6.708 0 0 1 12.26 0l.228.515-.229.515a6.708 6.708 0 0 1-12.259 0M.5 6.876l-.26.585a1.33 1.33 0 0 0 0 1.079l.26.584a8.208 8.208 0 0 0 15 0l.26-.584a1.33 1.33 0 0 0 0-1.08l-.26-.584a8.208 8.208 0 0 0-15 0M9.5 8a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0M11 8a3 3 0 1 1-6 0 3 3 0 0 1 6 0" clip-rule="evenodd"/>',
  'file-text': '<path fill-rule="evenodd" d="M5 13.5h6a1.5 1.5 0 0 0 1.5-1.5V7.243a1.5 1.5 0 0 0-.44-1.061L8.819 2.939a1.5 1.5 0 0 0-1.06-.439H5A1.5 1.5 0 0 0 3.5 4v8A1.5 1.5 0 0 0 5 13.5m9-6.257a3 3 0 0 0-.879-2.122L9.88 1.88A3 3 0 0 0 7.757 1H5a3 3 0 0 0-3 3v8a3 3 0 0 0 3 3h6a3 3 0 0 0 3-3zM5 8.25a.75.75 0 0 1 .75-.75h4.5a.75.75 0 0 1 0 1.5h-4.5A.75.75 0 0 1 5 8.25m.75 2.25a.75.75 0 0 0 0 1.5h2.5a.75.75 0 0 0 0-1.5z" clip-rule="evenodd"/>',
  gear: '<path fill-rule="evenodd" d="M7.199 2H8.8a.2.2 0 0 1 .2.2c0 1.808 1.958 2.939 3.524 2.034a.2.2 0 0 1 .271.073l.802 1.388a.2.2 0 0 1-.073.272c-1.566.904-1.566 3.164 0 4.069a.2.2 0 0 1 .073.271l-.802 1.388a.2.2 0 0 1-.271.073C10.958 10.863 9 11.993 9 13.8a.2.2 0 0 1-.199.2H7.2a.2.2 0 0 1-.2-.2c0-1.808-1.958-2.938-3.524-2.034a.2.2 0 0 1-.272-.073l-.8-1.388a.2.2 0 0 1 .072-.271c1.566-.905 1.566-3.165 0-4.07a.2.2 0 0 1-.073-.27l.801-1.389a.2.2 0 0 1 .272-.072C5.042 5.138 7 4.007 7 2.199c0-.11.089-.199.199-.199M5.5 2.2c0-.94.76-1.7 1.699-1.7H8.8c.94 0 1.7.76 1.7 1.7a.85.85 0 0 0 1.274.735a1.7 1.7 0 0 1 2.32.622l.802 1.388c.469.813.19 1.851-.622 2.32a.85.85 0 0 0 0 1.472a1.7 1.7 0 0 1 .622 2.32l-.802 1.388a1.7 1.7 0 0 1-2.32.622a.85.85 0 0 0-1.274.735c0 .939-.76 1.7-1.699 1.7H7.2a1.7 1.7 0 0 1-1.699-1.7a.85.85 0 0 0-1.274-.735a1.7 1.7 0 0 1-2.32-.622l-.802-1.388a1.7 1.7 0 0 1 .622-2.32a.85.85 0 0 0 0-1.471a1.7 1.7 0 0 1-.622-2.32l.801-1.389a1.7 1.7 0 0 1 2.32-.622A.85.85 0 0 0 5.5 2.2m4 5.8a1.5 1.5 0 1 1-3 0a1.5 1.5 0 0 1 3 0M11 8a3 3 0 1 1-6 0a3 3 0 0 1 6 0" clip-rule="evenodd"/>',
  globe: '<path fill-rule="evenodd" d="M9.208 12.346c-.485 1-.953 1.154-1.208 1.154s-.723-.154-1.208-1.154c-.372-.768-.647-1.858-.749-3.187a21 21 0 0 0 3.914 0c-.102 1.329-.377 2.419-.75 3.187m.788-4.699C9.358 7.714 8.69 7.75 8 7.75s-1.358-.036-1.996-.103c.037-1.696.343-3.075.788-3.993C7.277 2.654 7.745 2.5 8 2.5s.723.154 1.208 1.154c.445.918.75 2.297.788 3.993m1.478 1.306c-.085 1.516-.375 2.848-.836 3.874a5.5 5.5 0 0 0 2.843-4.364c-.621.199-1.295.364-2.007.49m1.918-2.043c-.572.204-1.21.379-1.901.514-.056-1.671-.354-3.14-.853-4.251a5.5 5.5 0 0 1 2.754 3.737m-8.883.514c.056-1.671.354-3.14.853-4.251A5.5 5.5 0 0 0 2.608 6.91c.572.204 1.21.379 1.901.514M2.52 8.463a5.5 5.5 0 0 0 2.843 4.364c-.46-1.026-.75-2.358-.836-3.874a15.5 15.5 0 0 1-2.007-.49M15 8A7 7 0 1 0 1 8a7 7 0 0 0 14 0" clip-rule="evenodd"/>',
  'hard-drive': '<path fill-rule="evenodd" d="M12 8.5a1.5 1.5 0 0 1 1.5 1.5v1a1.5 1.5 0 0 1-1.5 1.5H4A1.5 1.5 0 0 1 2.5 11v-1A1.5 1.5 0 0 1 4 8.5zm.89-1.366L11.488 4.33a1.5 1.5 0 0 0-1.342-.829H5.854a1.5 1.5 0 0 0-1.342.83L3.11 7.133A3 3 0 0 1 4 7h8a3 3 0 0 1 .89.134M15 9.18V11a3 3 0 0 1-3 3H4a3 3 0 0 1-3-3V9.18a5 5 0 0 1 .528-2.236L3.17 3.658A3 3 0 0 1 5.854 2h4.292a3 3 0 0 1 2.683 1.658l1.643 3.286A5 5 0 0 1 15 9.18m-6 .57a.75.75 0 0 0 0 1.5h2.5a.75.75 0 0 0 0-1.5z" clip-rule="evenodd"/>',
  house: '<path fill-rule="evenodd" d="M12.5 12.618c.307-.275.5-.674.5-1.118V6.977a1.5 1.5 0 0 0-.585-1.189l-3.5-2.692a1.5 1.5 0 0 0-1.83 0l-3.5 2.692A1.5 1.5 0 0 0 3 6.978V11.5A1.496 1.496 0 0 0 4.493 13H5V9.5a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2V13h.507c.381-.002.73-.146.993-.382m2-1.118a3 3 0 0 1-3 3h-7a3 3 0 0 1-3-3V6.977A3 3 0 0 1 2.67 4.6l3.5-2.692a3 3 0 0 1 3.66 0l3.5 2.692a3 3 0 0 1 1.17 2.378zm-5-2A.5.5 0 0 0 9 9H7a.5.5 0 0 0-.5.5V13h3z" clip-rule="evenodd"/>',
  key: '<path fill-rule="evenodd" d="M10.313 7.488L9 7.653v5.37a.5.5 0 0 1-.353.478l-1.62.498l-.006.001h-.008l-.007-.006l-.005-.007v-.003L7 13.979V7.653l-1.313-.165a1.5 1.5 0 0 1-1.271-1.144l-.588-2.5A1.5 1.5 0 0 1 5.288 2h5.424a1.5 1.5 0 0 1 1.46 1.844l-.588 2.5a1.5 1.5 0 0 1-1.271 1.144m2.731-.8A3 3 0 0 1 10.5 8.976v4.046a2 2 0 0 1-1.412 1.911l-1.62.499A1.52 1.52 0 0 1 5.5 13.979V8.977a3 3 0 0 1-2.544-2.29l-.588-2.5A3 3 0 0 1 5.288.5h5.424a3 3 0 0 1 2.92 3.687zM6.75 3.5a.75.75 0 0 0 0 1.5h2.5a.75.75 0 0 0 0-1.5z" clip-rule="evenodd"/>',
  link: '<path fill-rule="evenodd" d="M3.47 6.53a.75.75 0 0 1 1.06 1.061l-.727.727a2.743 2.743 0 0 0 3.879 3.879l.727-.727a.75.75 0 0 1 1.06 1.06l-.726.727a4.243 4.243 0 0 1-6-6zm8 1.879a.75.75 0 0 0 1.06 1.06l.727-.726a4.243 4.243 0 0 0-6-6l-.727.727a.75.75 0 0 0 1.061 1.06l.727-.727a2.743 2.743 0 0 1 3.879 3.879zm-.94-1.879a.75.75 0 1 0-1.06-1.06l-4 4a.75.75 0 1 0 1.06 1.06z" clip-rule="evenodd"/>',
  'list-check': '<path fill-rule="evenodd" d="M5.28 2.22a.75.75 0 0 1 0 1.06l-2 2a.75.75 0 0 1-1.06 0l-1-1a.75.75 0 0 1 1.06-1.06l.47.47 1.47-1.47a.75.75 0 0 1 1.06 0M6.5 3.75c0 .414.336.75.75.75h7a.75.75 0 0 0 0-1.5h-7a.75.75 0 0 0-.75.75m.75 3.5a.75.75 0 0 0 0 1.5h7a.75.75 0 0 0 0-1.5zm-1.97.03a.75.75 0 0 0-1.06-1.06L2.75 7.69l-.47-.47a.75.75 0 0 0-1.06 1.06l1 1a.75.75 0 0 0 1.06 0zm0 3.19a.75.75 0 0 1 0 1.06l-2 2a.75.75 0 0 1-1.06 0l-1-1a.75.75 0 1 1 1.06-1.06l.47.47 1.47-1.47a.75.75 0 0 1 1.06 0m1.97 1.03a.75.75 0 0 0 0 1.5h7a.75.75 0 0 0 0-1.5z" clip-rule="evenodd"/>',
  lock: '<path fill-rule="evenodd" d="M10.5 6V5a2.5 2.5 0 0 0-5 0v1zM4 5v1a3 3 0 0 0-3 3v3a3 3 0 0 0 3 3h8a3 3 0 0 0 3-3V9a3 3 0 0 0-3-3V5a4 4 0 0 0-8 0m6.5 2.5H12A1.5 1.5 0 0 1 13.5 9v3a1.5 1.5 0 0 1-1.5 1.5H4A1.5 1.5 0 0 1 2.5 12V9A1.5 1.5 0 0 1 4 7.5zm-1.75 2a.75.75 0 0 0-1.5 0v2a.75.75 0 0 0 1.5 0z" clip-rule="evenodd"/>',
  magnifier: '<path fill-rule="evenodd" d="M11.5 7a4.5 4.5 0 1 1-9 0a4.5 4.5 0 0 1 9 0m-.82 4.74a6 6 0 1 1 1.06-1.06l2.79 2.79a.75.75 0 1 1-1.06 1.06z" clip-rule="evenodd"/>',
  minus: '<path fill-rule="evenodd" d="M1.75 8a.75.75 0 0 1 .75-.75h11a.75.75 0 0 1 0 1.5h-11A.75.75 0 0 1 1.75 8" clip-rule="evenodd"/>',
  moon: '<path fill-rule="evenodd" d="M8 13.5a5.5 5.5 0 0 0 2.263-10.514a5.5 5.5 0 0 1-7.278 7.278A5.5 5.5 0 0 0 8 13.5M1.045 8.795a7.001 7.001 0 1 0 7.75-7.75l-.028-.003A7 7 0 0 0 8 1c-.527 0-.59.842-.185 1.18a4 4 0 0 1 .342.322A4 4 0 1 1 2.18 7.814C1.842 7.41 1 7.474 1 8a7 7 0 0 0 .045.794" clip-rule="evenodd"/>',
  palette: '<path fill-rule="evenodd" d="M12.012 10c.431.004.764-.15 1.002-.411c.244-.268.486-.762.486-1.589a5.5 5.5 0 1 0-5.17 5.491a4.3 4.3 0 0 1-.106-.89a2.37 2.37 0 0 1 .495-1.48c.386-.493.92-.763 1.448-.914C10.69 10.06 11.303 10 12 10zM8.43 14.01v-.005zM12 11.5c1.66.013 3-1.25 3-3.5a7 7 0 1 0-7 7c2.19 0 2.011-.83 1.827-1.68c-.194-.898-.393-1.82 2.173-1.82M9 5a1 1 0 1 1-2 0a1 1 0 0 1 2 0m2 2.75a1 1 0 1 0 0-2a1 1 0 0 0 0 2m-4.75-1a1 1 0 1 1-2 0a1 1 0 0 1 2 0M5.75 11a1 1 0 1 0 0-2a1 1 0 0 0 0 2" clip-rule="evenodd"/>',
  'paper-plane': '<path fill-rule="evenodd" d="M7.29 13.904L5.25 10.75L2.096 8.71a2.4 2.4 0 0 1 .5-4.278l9.273-3.296a2.346 2.346 0 0 1 2.996 2.995L13.45 3.63a.844.844 0 0 0-1.08-1.08L3.1 5.846a.9.9 0 0 0-.19 1.604l2.78 1.799l3.279-3.28a.75.75 0 1 1 1.06 1.061L6.75 10.31l1.799 2.779a.9.9 0 0 0 1.604-.188l3.297-9.272l1.413.502l-3.296 9.273a2.4 2.4 0 0 1-4.277.5" clip-rule="evenodd"/>',
  pause: '<path d="M5.25 1.5C6.216 1.5 7 2.284 7 3.25v9.5a1.75 1.75 0 0 1-1.75 1.75h-2l-.179-.009A1.75 1.75 0 0 1 1.51 12.93l-.01-.18v-9.5a1.75 1.75 0 0 1 1.571-1.741L3.25 1.5zm7.5 0c.966 0 1.75.784 1.75 1.75v9.5a1.75 1.75 0 0 1-1.75 1.75h-2l-.179-.009A1.75 1.75 0 0 1 9.01 12.93L9 12.75v-9.5a1.75 1.75 0 0 1 1.571-1.741l.179-.009zM3.25 3a.25.25 0 0 0-.25.25v9.5c0 .138.112.25.25.25h2a.25.25 0 0 0 .25-.25v-9.5A.25.25 0 0 0 5.25 3zm7.5 0a.25.25 0 0 0-.25.25v9.5c0 .138.112.25.25.25h2a.25.25 0 0 0 .25-.25v-9.5a.25.25 0 0 0-.25-.25z"/>',
  pencil: '<path fill-rule="evenodd" d="M11.423 1A3.577 3.577 0 0 1 15 4.577c0 .27-.108.53-.3.722l-.528.529-1.971 1.971-5.059 5.059a3 3 0 0 1-1.533.82l-2.638.528a1 1 0 0 1-1.177-1.177l.528-2.638a3 3 0 0 1 .82-1.533l5.059-5.059 2.5-2.5c.191-.191.451-.299.722-.299m-2.31 4.009-4.91 4.91a1.5 1.5 0 0 0-.41.766l-.38 1.903 1.902-.38a1.5 1.5 0 0 0 .767-.41l4.91-4.91a2.08 2.08 0 0 0-1.88-1.88m3.098.658a3.6 3.6 0 0 0-1.878-1.879l1.28-1.28c.995.09 1.788.884 1.878 1.88z" clip-rule="evenodd"/>',
  person: '<path d="M8 8.5c3.85 0 7 2.5 7 4.5a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2c0-2 3.15-4.5 7-4.5M8 10c-1.61 0-3.064.526-4.092 1.234C2.798 12.001 2.5 12.733 2.5 13a.5.5 0 0 0 .5.5h10a.5.5 0 0 0 .5-.5c0-.267-.297-1-1.408-1.766C11.064 10.526 9.609 10 8 10m0-9a3.5 3.5 0 1 1 0 7a3.5 3.5 0 0 1 0-7m0 1.5a2 2 0 1 0 0 4a2 2 0 0 0 0-4"/>',
  persons: '<path fill-rule="evenodd" d="M5.5 6a1.5 1.5 0 1 0 0-3a1.5 1.5 0 0 0 0 3m0 1.5a3 3 0 1 0 0-6a3 3 0 0 0 0 6m-3.029 2.886c-.777.54-.971 1.063-.971 1.306c0 .446.362.808.808.808h6.384a.81.81 0 0 0 .808-.808c0-.244-.194-.767-.971-1.306C7.792 9.875 6.719 9.5 5.5 9.5s-2.292.375-3.029.886M0 11.692C0 9.846 2.475 8 5.5 8c1.18 0 2.278.281 3.177.734A5.67 5.67 0 0 1 11.5 8c2.475 0 4.5 1.538 4.5 3.077A1.923 1.923 0 0 1 14.077 13h-3.483c-.416.604-1.113 1-1.902 1H2.308A2.31 2.31 0 0 1 0 11.692m10.991-.192h3.086c.234 0 .423-.19.423-.423c0-.103-.096-.472-.688-.89c-.554-.393-1.375-.687-2.312-.687c-.517 0-.999.09-1.42.236c.526.534.854 1.146.911 1.764M12.5 5a1 1 0 1 1-2 0a1 1 0 0 1 2 0M14 5a2.5 2.5 0 1 1-5 0a2.5 2.5 0 0 1 5 0" clip-rule="evenodd"/>',
  play: '<path d="M14.642 6.285c1.294.777 1.294 2.653 0 3.43L5.53 15.183c-1.292.775-2.924-.102-3.025-1.571l-.005-.144V2.532l.005-.143C2.605.919 4.238.043 5.53.818zm-.771 2.144a.5.5 0 0 0 0-.857L4.756 2.104A.5.5 0 0 0 4 2.532v10.936a.5.5 0 0 0 .757.429z"/>',
  'plug-connection': '<path fill-rule="evenodd" d="M15.53 1.53A.75.75 0 0 0 14.47.47l-1.29 1.29a4.24 4.24 0 0 0-5.423.483l-.58.58a.96.96 0 0 0 0 1.354l4.646 4.646a.96.96 0 0 0 1.354 0l.58-.58a4.24 4.24 0 0 0 .484-5.423zm-8.5 4.94a.75.75 0 0 1 0 1.06L5.78 8.78l1.44 1.44 1.25-1.25a.75.75 0 0 1 1.06 1.06l-1.25 1.25.543.543a.96.96 0 0 1 0 1.354l-.58.58a4.24 4.24 0 0 1-5.423.484l-1.29 1.29A.75.75 0 0 1 .47 14.47l1.29-1.29a4.24 4.24 0 0 1 .483-5.423l.58-.58a.96.96 0 0 1 1.354 0l.543.543 1.25-1.25a.75.75 0 0 1 1.06 0M3.5 8.62l-.197.197a2.743 2.743 0 0 0 3.879 3.879l.197-.197zm9.197-1.439-.197.197L8.621 3.5l.197-.197a2.743 2.743 0 0 1 3.879 3.879" clip-rule="evenodd"/>',
  plus: '<path fill-rule="evenodd" d="M8 1.75a.75.75 0 0 1 .75.75v4.75h4.75a.75.75 0 0 1 0 1.5H8.75v4.75a.75.75 0 0 1-1.5 0V8.75H2.5a.75.75 0 0 1 0-1.5h4.75V2.5A.75.75 0 0 1 8 1.75" clip-rule="evenodd"/>',
  'qr-code': '<path fill-rule="evenodd" d="M8.75 2.25a.75.75 0 0 0-1.5 0v5h-5a.75.75 0 0 0 0 1.5h5.5a1 1 0 0 0 1-1zM7.25 11a1 1 0 0 1 1-1H11a.75.75 0 0 1 0 1.5H8.75v2.25a.75.75 0 0 1-1.5 0zM13 13h-2.25a.75.75 0 0 0 0 1.5h2.75a1 1 0 0 0 1-1V8.25a1 1 0 0 0-1-1h-2.75a.75.75 0 0 0 0 1.5H13zM3 4.5V3h1.5v1.5zm-1.5-2a1 1 0 0 1 1-1H5a1 1 0 0 1 1 1V5a1 1 0 0 1-1 1H2.5a1 1 0 0 1-1-1zm1.5 9V13h1.5v-1.5zM2.5 10a1 1 0 0 0-1 1v2.5a1 1 0 0 0 1 1H5a1 1 0 0 0 1-1V11a1 1 0 0 0-1-1zm9-5.5V3H13v1.5zm-1.5-2a1 1 0 0 1 1-1h2.5a1 1 0 0 1 1 1V5a1 1 0 0 1-1 1H11a1 1 0 0 1-1-1z" clip-rule="evenodd"/>',
  server: '<path fill-rule="evenodd" d="M4 3.5h8A1.5 1.5 0 0 1 13.5 5v2.25h-11V5A1.5 1.5 0 0 1 4 3.5M2.5 8.75V11A1.5 1.5 0 0 0 4 12.5h8a1.5 1.5 0 0 0 1.5-1.5V8.75zM1 5a3 3 0 0 1 3-3h8a3 3 0 0 1 3 3v6a3 3 0 0 1-3 3H4a3 3 0 0 1-3-3zm2.75.5a.75.75 0 0 1 .75-.75H7a.75.75 0 0 1 0 1.5H4.5a.75.75 0 0 1-.75-.75m.75 4.25a.75.75 0 0 0 0 1.5H7a.75.75 0 0 0 0-1.5z" clip-rule="evenodd"/>',
  shield: '<path fill-rule="evenodd" d="m3.003 4.702l4.22-2.025a1.8 1.8 0 0 1 1.554 0l4.22 2.025a.89.89 0 0 1 .503.8V6a8.55 8.55 0 0 1-3.941 7.201l-.986.631a1.06 1.06 0 0 1-1.146 0l-.986-.63A8.55 8.55 0 0 1 2.5 6v-.498c0-.341.196-.652.503-.8m3.57-3.377L2.354 3.35A2.39 2.39 0 0 0 1 5.502V6a10.05 10.05 0 0 0 4.632 8.465l.986.63a2.56 2.56 0 0 0 2.764 0l.986-.63A10.05 10.05 0 0 0 15 6v-.498c0-.918-.526-1.755-1.354-2.152l-4.22-2.025a3.3 3.3 0 0 0-2.852 0" clip-rule="evenodd"/>',
  'shield-check': '<path fill-rule="evenodd" d="m3.003 4.702l4.22-2.025a1.8 1.8 0 0 1 1.554 0l4.22 2.025a.89.89 0 0 1 .503.8V6a8.55 8.55 0 0 1-3.941 7.201l-.986.631a1.06 1.06 0 0 1-1.146 0l-.986-.63A8.55 8.55 0 0 1 2.5 6v-.498c0-.341.196-.652.503-.8m3.57-3.377L2.354 3.35A2.39 2.39 0 0 0 1 5.502V6a10.05 10.05 0 0 0 4.632 8.465l.986.63a2.56 2.56 0 0 0 2.764 0l.986-.63A10.05 10.05 0 0 0 15 6v-.498c0-.918-.526-1.755-1.354-2.152l-4.22-2.025a3.3 3.3 0 0 0-2.852 0M11.1 6.45a.75.75 0 1 0-1.2-.9L7.419 8.858L6.03 7.47a.75.75 0 0 0-1.06 1.06l2 2a.75.75 0 0 0 1.13-.08z" clip-rule="evenodd"/>',
  'shield-exclamation': '<path fill-rule="evenodd" d="m3.003 4.702 4.22-2.025a1.8 1.8 0 0 1 1.554 0l4.22 2.025a.89.89 0 0 1 .503.8V6a8.55 8.55 0 0 1-3.941 7.201l-.986.631a1.06 1.06 0 0 1-1.146 0l-.986-.63A8.55 8.55 0 0 1 2.5 6v-.498c0-.341.196-.652.503-.8m3.57-3.377L2.354 3.35A2.39 2.39 0 0 0 1 5.502V6a10.05 10.05 0 0 0 4.632 8.465l.986.63a2.56 2.56 0 0 0 2.764 0l.986-.63A10.05 10.05 0 0 0 15 6v-.498c0-.918-.526-1.755-1.354-2.152l-4.22-2.025a3.3 3.3 0 0 0-2.852 0M8 4.75a.75.75 0 0 1 .75.75v2a.75.75 0 0 1-1.5 0v-2A.75.75 0 0 1 8 4.75m1 5.75a1 1 0 1 1-2 0 1 1 0 0 1 2 0" clip-rule="evenodd"/>',
  sliders: '<path fill-rule="evenodd" d="M7.5 5a1.5 1.5 0 1 1-3 0a1.5 1.5 0 0 1 3 0m1.405.75a3.001 3.001 0 0 1-5.81 0H1.747a.75.75 0 0 1 0-1.5h1.348a3.001 3.001 0 0 1 5.81 0h5.345a.75.75 0 0 1 0 1.5zm-7.158 4.5h5.345a3.001 3.001 0 0 1 5.811 0h1.347a.75.75 0 1 1 0 1.5h-1.347a3.001 3.001 0 0 1-5.81 0H1.746a.75.75 0 0 1 0-1.5m8.25-.75a1.5 1.5 0 1 0 0 3a1.5 1.5 0 0 0 0-3" clip-rule="evenodd"/>',
  smartphone: '<path fill-rule="evenodd" d="M12 3.5v9a1.5 1.5 0 0 1-1.5 1.5h-5A1.5 1.5 0 0 1 4 12.5v-9A1.5 1.5 0 0 1 5.5 2h5A1.5 1.5 0 0 1 12 3.5m-1.5-3a3 3 0 0 1 3 3v9a3 3 0 0 1-3 3h-5a3 3 0 0 1-3-3v-9a3 3 0 0 1 3-3zM6.25 11a.75.75 0 0 0 0 1.5h3.5a.75.75 0 0 0 0-1.5z" clip-rule="evenodd"/>',
  stethoscope: '<path fill-rule="evenodd" d="M3.513 2.452a.75.75 0 0 0-.526-1.404l-1.027.385A2.25 2.25 0 0 0 .5 3.539V6a4.75 4.75 0 0 0 4.274 4.727 4.75 4.75 0 0 0 9.476-.477v-.364a2.501 2.501 0 1 0-1.5 0v.364a3.25 3.25 0 0 1-6.477.39A4.75 4.75 0 0 0 10 6V3.54a2.25 2.25 0 0 0-1.46-2.107l-1.027-.385a.75.75 0 1 0-.526 1.404l1.026.385a.75.75 0 0 1 .487.702V6A3.25 3.25 0 1 1 2 6V3.54a.75.75 0 0 1 .487-.703zM13.5 8.5a1 1 0 1 0 0-2 1 1 0 0 0 0 2" clip-rule="evenodd"/>',
  sun: '<path fill-rule="evenodd" d="M8 3a.75.75 0 0 1-.75-.75V.75a.75.75 0 0 1 1.5 0v1.5A.75.75 0 0 1 8 3m0 7.5a2.5 2.5 0 1 0 0-5a2.5 2.5 0 0 0 0 5M8 12a4 4 0 1 0 0-8a4 4 0 0 0 0 8m-.75 3.25a.75.75 0 0 0 1.5 0v-1.5a.75.75 0 0 0-1.5 0zM13 8a.75.75 0 0 1 .75-.75h1.5a.75.75 0 0 1 0 1.5h-1.5A.75.75 0 0 1 13 8M.75 7.25a.75.75 0 0 0 0 1.5h1.5a.75.75 0 0 0 0-1.5zm10.786-2.786a.75.75 0 0 1 0-1.06l1.06-1.06a.75.75 0 0 1 1.06 1.06l-1.06 1.06a.75.75 0 0 1-1.06 0m-9.193 8.132a.75.75 0 0 0 1.06 1.06l1.062-1.06a.75.75 0 0 0-1.061-1.06zm9.193-1.06a.75.75 0 0 1 1.06 0l1.06 1.06a.75.75 0 0 1-1.06 1.06l-1.06-1.06a.75.75 0 0 1 0-1.06M3.404 2.343a.75.75 0 0 0-1.06 1.06l1.06 1.061a.75.75 0 1 0 1.06-1.06z" clip-rule="evenodd"/>',
  terminal: '<path fill-rule="evenodd" d="M12 3.5H4A1.5 1.5 0 0 0 2.5 5v6A1.5 1.5 0 0 0 4 12.5h8a1.5 1.5 0 0 0 1.5-1.5V5A1.5 1.5 0 0 0 12 3.5M4 2a3 3 0 0 0-3 3v6a3 3 0 0 0 3 3h8a3 3 0 0 0 3-3V5a3 3 0 0 0-3-3zm.47 8.53a.75.75 0 0 1 0-1.06L5.94 8L4.47 6.53a.75.75 0 0 1 1.06-1.06l2 2a.75.75 0 0 1 0 1.06l-2 2a.75.75 0 0 1-1.06 0M8.75 9.5a.75.75 0 0 0 0 1.5h2.5a.75.75 0 0 0 0-1.5z" clip-rule="evenodd"/>',
  'trash-bin': '<path fill-rule="evenodd" d="M9 2H7a.5.5 0 0 0-.5.5V3h3v-.5A.5.5 0 0 0 9 2m2 1v-.5a2 2 0 0 0-2-2H7a2 2 0 0 0-2 2V3H2.251a.75.75 0 0 0 0 1.5h.312l.317 7.625A3 3 0 0 0 5.878 15h4.245a3 3 0 0 0 2.997-2.875l.318-7.625h.312a.75.75 0 0 0 0-1.5zm.936 1.5H4.064l.315 7.562A1.5 1.5 0 0 0 5.878 13.5h4.245a1.5 1.5 0 0 0 1.498-1.438zm-6.186 2v5a.75.75 0 0 0 1.5 0v-5a.75.75 0 0 0-1.5 0m3.75-.75a.75.75 0 0 1 .75.75v5a.75.75 0 0 1-1.5 0v-5a.75.75 0 0 1 .75-.75" clip-rule="evenodd"/>',
  'triangle-exclamation': '<path fill-rule="evenodd" d="M7.134 2.994L2.217 11.5a1 1 0 0 0 .866 1.5h9.834a1 1 0 0 0 .866-1.5L8.866 2.993a1 1 0 0 0-1.732 0m3.03-.75c-.962-1.665-3.366-1.665-4.329 0L.918 10.749c-.963 1.666.24 3.751 2.165 3.751h9.834c1.925 0 3.128-2.085 2.164-3.751zM8 5a.75.75 0 0 1 .75.75v2a.75.75 0 0 1-1.5 0v-2A.75.75 0 0 1 8 5m1 5.75a1 1 0 1 1-2 0a1 1 0 0 1 2 0" clip-rule="evenodd"/>',
  xmark: '<path fill-rule="evenodd" d="M3.47 3.47a.75.75 0 0 1 1.06 0L8 6.94l3.47-3.47a.75.75 0 1 1 1.06 1.06L9.06 8l3.47 3.47a.75.75 0 1 1-1.06 1.06L8 9.06l-3.47 3.47a.75.75 0 0 1-1.06-1.06L6.94 8L3.47 4.53a.75.75 0 0 1 0-1.06" clip-rule="evenodd"/>',
};

export const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (ch) => (
  { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]
));

export const isPhone = () => document.documentElement.dataset.device === 'phone';
export const isDark = () => document.documentElement.dataset.theme === 'dark';

export function icSvg(name) {
  const d = ICONS[name] || ICONS['circle-info'];
  return `<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true" focusable="false">${d}</svg>`;
}

export function ic(name, size = 16, cls = '') {
  return `<span class="gi${cls ? ` ${cls}` : ''}" style="width:${size}px;height:${size}px" aria-hidden="true">${icSvg(name)}</span>`;
}

export function frag(htmlStr) {
  const tpl = document.createElement('template');
  tpl.innerHTML = String(htmlStr).trim();
  return tpl.content.firstElementChild;
}

export const icon = (name, size = 16, cls = '') => frag(ic(name, size, cls));

export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  Object.entries(attrs || {}).forEach(([k, v]) => {
    if (k === 'class') node.className = (v === null || v === undefined) ? '' : String(v);
    else if (k === 'text') node.textContent = (v === null || v === undefined) ? '' : String(v);
    else if (k === 'html') node.innerHTML = (v === null || v === undefined) ? '' : String(v);
    else if (k.startsWith('on') && typeof v === 'function') node.addEventListener(k.slice(2).toLowerCase(), v);
    else if (v !== undefined && v !== null && v !== false) node.setAttribute(k, v === true ? '' : String(v));
  });
  children.flat().forEach((c) => {
    if (c !== null && c !== undefined && typeof c !== 'boolean') {
      node.append(typeof c === 'string' || typeof c === 'number' ? document.createTextNode(String(c)) : c);
    }
  });
  return node;
}

// ── Formatting helpers ──────────────────────────────────────────────────
const localeCode = () => (getLang() === 'en' ? 'en-US' : 'ru-RU');

export const fmtNum = (n) => (n === null || n === undefined || n === '' || Number.isNaN(Number(n))
  ? '—'
  : Number(n).toLocaleString(localeCode()));

export const fmtShort = (n) => {
  const numVal = Number(n) || 0;
  if (numVal >= 1e6) return (numVal / 1e6).toFixed(1).replace(/\.0$/, '') + 'M';
  if (numVal >= 1e4) return Math.round(numVal / 1e3) + t('ui_unit_thousand');
  return fmtNum(numVal);
};

export function fmtBytes(rawBytes) {
  const n = Number(rawBytes) || 0;
  const en = getLang() === 'en';
  if (n <= 0) return en ? '0 B' : '0 Б';
  const units = en ? ['B', 'KB', 'MB', 'GB', 'TB'] : ['Б', 'КБ', 'МБ', 'ГБ', 'ТБ'];
  let val = n;
  let idx = 0;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  const str = val >= 100 || idx === 0 ? String(Math.round(val)) : val.toFixed(1).replace(/\.0$/, '');
  return `${str} ${units[idx]}`;
}

export const fmtPct = (v) => (v === null || v === undefined || Number.isNaN(Number(v)) ? '—' : `${Math.round(Number(v))}%`);

export function humanDate(iso) {
  if (!iso || typeof iso !== 'string') return '';
  const m = iso.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (m) return getLang() === 'en' ? `${m[1]}-${m[2]}-${m[3]}` : `${m[3]}.${m[2]}.${m[1]}`;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(localeCode(), { dateStyle: 'short', timeStyle: 'short' });
}

export function daysUntil(iso) {
  if (!iso || !/^\d{4}-\d{2}-\d{2}$/.test(iso)) return null;
  const target = Date.parse(iso + 'T00:00:00Z');
  if (!Number.isFinite(target)) return null;
  return Math.floor((target - Date.now()) / 86400000);
}

export function fmtAgo(ts) {
  if (!ts) return '—';
  const sec = typeof ts === 'number' ? ts : (Date.parse(String(ts)) / 1000 || 0);
  if (!sec || sec <= 0) return '—';
  const diff = Math.max(0, Math.round(Date.now() / 1000 - sec));
  if (diff < 60) return `${diff} ${t('ui_unit_sec')}`;
  if (diff < 3600) return `${Math.round(diff / 60)} ${t('ui_unit_min')}`;
  if (diff < 86400) return `${Math.round(diff / 3600)} ${t('ui_unit_hour')}`;
  return `${Math.round(diff / 86400)} ${t('ui_unit_day')}`;
}

export function certBadge(days) {
  if (days === null || days === undefined || days === '') return [t('ui_lib_cert_unknown'), 'default'];
  const n = Number(days);
  if (!Number.isFinite(n)) return [t('ui_lib_cert_unknown'), 'default'];
  if (n <= 0) return [t('ui_lib_cert_expired'), 'danger'];
  if (n <= 14) return [t('ui_lib_cert_expiring', n), 'warning'];
  return [t('ui_lib_cert_days', n), 'success'];
}

export function cleanOwnerLabel(raw) {
  if (raw === null || raw === undefined) return '';
  let s = String(raw).trim();
  if (!s) return '';
  s = s.replace(/^(?:0\.0\.0\.0|\[::\]|::|\*)\s*[·•\-:]\s*/i, '').trim();
  s = s.replace(/\s*\(pid=\d+\)/gi, '').trim();
  s = s.replace(
    /^((?:go[A-Za-z0-9]+|3X-UI|X-UI|AmneziaWG|Kaskad|AdGuard|Pi-hole|Caddy|Traefik|HAProxy|Nginx|Apache|systemd-resolved)[^()]*?)\s*\((?:nginx|xray[^)]*|x-ui|telemt[^)]*|dnsdist|amneziawg[^)]*|wireproxy[^)]*|caddy|haproxy|apache2?|httpd|node|python3?)\)\s*$/i,
    '$1',
  ).trim();
  s = s.replace(/\s*\((?:nginx|xray[^)]*)\)\s*$/i, '').trim();
  if (/^xray(?:[-_][a-z0-9._-]+)*$/i.test(s)) return 'Xray';
  s = s.replace(/\bxray-linux-[a-z0-9._-]+\b/gi, 'Xray');
  return s;
}

export function formatCertIssuer(raw) {
  if (raw === null || raw === undefined) return '—';
  const s = String(raw).trim();
  if (!s || s === '—') return '—';
  const body = s.replace(/^issuer\s*=\s*/i, '').trim();
  const fields = {};
  const re = /(?:^|[,/])\s*([A-Za-z]+)\s*=\s*("([^"]*)"|[^,/]+)/g;
  let m;
  while ((m = re.exec(body)) !== null) {
    const k = m[1].toUpperCase();
    const v = (m[3] !== undefined ? m[3] : m[2]).trim();
    if (v && !fields[k]) fields[k] = v;
  }
  const org = fields.O || '';
  const cn = fields.CN || '';
  if (org && cn) {
    if (cn.toLowerCase() === org.toLowerCase()) return org;
    return `${org} (${cn})`;
  }
  if (org) return org;
  if (cn) return cn;
  return body;
}

export function extractNeighbourPorts(comp) {
  const seen = new Set();
  const out = [];
  const addPort = (portNum, proto = 'tcp') => {
    const p = Number(portNum);
    if (!Number.isFinite(p) || p < 1 || p > 65535) return;
    const tag = `:${p}${String(proto || '').toLowerCase() === 'udp' ? '/udp' : ''}`;
    if (!seen.has(tag)) {
      seen.add(tag);
      out.push(tag);
    }
  };
  if (comp && Array.isArray(comp.ports) && comp.ports.length) {
    comp.ports.forEach((p) => {
      if (!p) return;
      const ip = String(p.ip || '').trim().toLowerCase();
      if (ip === '127.0.0.1' || ip === '::1' || ip === '[::1]' || ip === 'localhost') return;
      addPort(p.port, p.proto);
    });
  }
  if (!out.length && comp && comp.summary && comp.summary !== '-') {
    const chunks = String(comp.summary).split(';');
    chunks.forEach((chunk) => {
      const ch = chunk.trim();
      if (/^(?:127\.0\.0\.1|\[?::1\]?|localhost)\b/i.test(ch)) return;
      const re = /:(\d{1,5})(\/udp)?\b/gi;
      let m;
      while ((m = re.exec(ch)) !== null) {
        addPort(m[1], m[2] ? 'udp' : 'tcp');
      }
    });
  }
  const rank = (tag) => {
    if (tag === ':443') return 0;
    if (tag === ':80') return 1;
    if (tag === ':853') return 2;
    return 3;
  };
  return out.sort((a, b) => rank(a) - rank(b));
}

export function hueOf(str) {
  let hh = 0;
  for (const ch of String(str || '')) hh = (hh * 31 + ch.charCodeAt(0)) % 360;
  return hh;
}

export function avatarStyle(name) {
  const hh = hueOf(name);
  return isDark()
    ? `background:oklch(0.30 0.06 ${hh});color:oklch(0.90 0.06 ${hh})`
    : `background:oklch(0.93 0.04 ${hh});color:oklch(0.32 0.09 ${hh})`;
}

export function initials(name) {
  const clean = String(name || '?').trim();
  const words = clean.split(/\s+/).filter(Boolean);
  if (words.length > 1 && /^[A-Za-zА-Яа-яЁё0-9]/.test(words[1])) {
    return (words[0][0] + words[1][0]).toUpperCase();
  }
  return clean.slice(0, 2).toUpperCase();
}

export function randomSecret(len = 16, alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789') {
  const arr = new Uint32Array(len);
  if (typeof crypto !== 'undefined' && crypto.getRandomValues) {
    crypto.getRandomValues(arr);
  } else {
    for (let i = 0; i < len; i += 1) arr[i] = Math.floor(Math.random() * 0xffffffff);
  }
  let out = '';
  for (let i = 0; i < len; i += 1) out += alphabet[arr[i] % alphabet.length];
  return out;
}

// ── Clipboard & Toasts ──────────────────────────────────────────────────
let toastTimer = null;

export function toast(title, desc = '', kind = 'success') {
  if (typeof desc === 'boolean') {
    kind = desc ? 'danger' : 'success';
    desc = '';
  }
  const host = document.getElementById('toastHost');
  if (!host) return;
  host.innerHTML = '';
  const icoMap = { accent: 'palette', success: 'check', danger: 'circle-exclamation', warning: 'triangle-exclamation', info: 'circle-info' };
  const icoName = icoMap[kind] || 'circle-info';
  const toneCls = kind !== 'success' ? ` gx-toast__ic--${kind === 'info' ? 'accent' : kind}` : '';
  const node = el('div', { class: 'gx-toast', role: 'status', 'aria-live': 'polite' },
    el('span', { class: `gx-toast__ic${toneCls}`, html: ic(icoName, 14) }),
    el('div', { class: 'gx-toast__b' },
      el('b', { text: String(title || '') }),
      desc ? el('span', { text: String(desc) }) : null),
    el('button', {
      type: 'button',
      class: 'gx-toast__x',
      'aria-label': t('ui_dlg_close'),
      html: ic('xmark', 13),
      onclick: () => { host.innerHTML = ''; },
    }));
  host.append(node);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { if (node.parentNode) node.remove(); }, kind === 'danger' ? 6000 : 3200);
}

export async function copyText(value, opts = {}) {
  try {
    const str = String(value ?? '');
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(str);
    } else {
      const ta = document.createElement('textarea');
      ta.value = str;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.append(ta);
      ta.select();
      document.execCommand('copy');
      ta.remove();
    }
    if (!opts.quiet) toast(t('ui_ov_copied'));
    return true;
  } catch (e) {
    toast(t('ui_copy_failed'), '', 'danger');
    return false;
  }
}

// ── Reusable UI Components (U.*) ────────────────────────────────────────
const TONE_ICON = {
  warning: 'triangle-exclamation',
  danger: 'circle-exclamation',
  success: 'circle-check',
  accent: 'circle-info',
  default: 'circle-info',
};

export function setBtnLoading(btn, loading, busyLabel) {
  if (!btn) return;
  const hasBusyLabel = busyLabel !== undefined && busyLabel !== null && busyLabel !== '';

  if (loading) {
    let st = btn._loadingState;
    if (!st) {
      const rectW = typeof btn.getBoundingClientRect === 'function'
        ? Math.ceil(btn.getBoundingClientRect().width)
        : 0;
      const w = Math.max(Number(btn.offsetWidth) || 0, rectW);
      const prevAriaLabel = typeof btn.getAttribute === 'function' ? btn.getAttribute('aria-label') : null;
      const origText = String(btn.textContent || '').trim();
      const childList = Array.from(btn.children || btn.childNodes || []);
      const hasDirectIcon = childList.some((c) => c && c.classList && c.classList.contains('gi'));

      st = {
        prevMinWidth: (btn.style && btn.style.minWidth) || '',
        prevAriaLabel,
        origText,
        spinner: null,
        swappedNodes: null,
        busySpan: null,
        overlay: false,
        ghostWrap: null,
        ghostNodes: null,
      };
      if (w > 0 && btn.style) btn.style.minWidth = `${w}px`;
      btn.disabled = true;
      if (btn.classList) btn.classList.add('is-loading');
      if (typeof btn.setAttribute === 'function') btn.setAttribute('aria-busy', 'true');

      const spin = el('span', { class: 'gx-spin gx-spin--btn', 'aria-hidden': 'true' });
      st.spinner = spin;

      if (!hasDirectIcon && !hasBusyLabel && btn.childNodes && btn.childNodes.length) {
        const ghostNodes = Array.from(btn.childNodes);
        const ghostWrap = el('span', { class: 'gx-btn__ghost', 'aria-hidden': 'true' });
        ghostNodes.forEach((child) => {
          if (typeof child.remove === 'function') child.remove();
          else if (typeof btn.removeChild === 'function') btn.removeChild(child);
          ghostWrap.append(child);
        });
        st.overlay = true;
        st.ghostWrap = ghostWrap;
        st.ghostNodes = ghostNodes;
        if (btn.classList) btn.classList.add('is-loading-overlay');
        if (!prevAriaLabel && origText && typeof btn.setAttribute === 'function') {
          btn.setAttribute('aria-label', origText);
        }
        btn.append(ghostWrap, spin);
      } else {
        if (typeof btn.prepend === 'function') btn.prepend(spin);
        else if (typeof btn.insertBefore === 'function') btn.insertBefore(spin, btn.firstChild || null);
        else if (typeof btn.append === 'function') btn.append(spin);
      }
      btn._loadingState = st;
    }

    if (hasBusyLabel) {
      if (st.overlay && st.ghostWrap) {
        if (btn.classList) btn.classList.remove('is-loading-overlay');
        if (typeof st.ghostWrap.remove === 'function') st.ghostWrap.remove();
        if (Array.isArray(st.ghostNodes) && typeof btn.append === 'function') {
          st.ghostNodes.forEach((child) => btn.append(child));
        }
        if (st.prevAriaLabel === null && typeof btn.removeAttribute === 'function') {
          btn.removeAttribute('aria-label');
        }
        st.overlay = false;
        st.ghostWrap = null;
        st.ghostNodes = null;
      }
      if (st.busySpan) {
        st.busySpan.textContent = String(busyLabel);
      } else if (btn.childNodes) {
        const swapped = [];
        Array.from(btn.childNodes).forEach((child) => {
          if (child === st.spinner) return;
          if (child.classList && child.classList.contains('gi')) return;
          swapped.push(child);
        });
        swapped.forEach((child) => {
          if (typeof child.remove === 'function') child.remove();
          else if (typeof btn.removeChild === 'function') btn.removeChild(child);
        });
        const busySpan = el('span', { class: 'gx-btn__blbl', text: String(busyLabel) });
        st.swappedNodes = swapped;
        st.busySpan = busySpan;
        btn.append(busySpan);
      }
    }
    return;
  }

  const st = btn._loadingState;
  delete btn._loadingState;
  btn.disabled = false;
  if (btn.classList) {
    btn.classList.remove('is-loading');
    btn.classList.remove('is-loading-overlay');
  }
  if (typeof btn.removeAttribute === 'function') btn.removeAttribute('aria-busy');
  if (st && st.spinner && typeof st.spinner.remove === 'function') {
    st.spinner.remove();
  } else if (typeof btn.querySelectorAll === 'function') {
    btn.querySelectorAll('.gx-spin--btn').forEach((n) => n.remove());
  }
  if (st && st.ghostWrap) {
    if (typeof st.ghostWrap.remove === 'function') st.ghostWrap.remove();
    if (Array.isArray(st.ghostNodes) && typeof btn.append === 'function') {
      st.ghostNodes.forEach((child) => btn.append(child));
    }
    if (st.prevAriaLabel !== null && typeof btn.setAttribute === 'function') {
      btn.setAttribute('aria-label', st.prevAriaLabel);
    } else if (typeof btn.removeAttribute === 'function') {
      btn.removeAttribute('aria-label');
    }
  }
  if (st && st.busySpan) {
    if (typeof st.busySpan.remove === 'function') st.busySpan.remove();
    if (Array.isArray(st.swappedNodes) && typeof btn.append === 'function') {
      st.swappedNodes.forEach((child) => btn.append(child));
    }
  }
  if (btn.style) btn.style.minWidth = st ? st.prevMinWidth : '';
}

export const U = {
  setBtnLoading,

  btn(label, kind = 'tertiary', onClick = null, o = {}) {
    const KC = {
      primary: 'ga-btn--primary',
      tertiary: 'ga-btn--tertiary',
      ghost: 'ga-btn--ghost',
      danger: 'ga-btn--danger',
      dsoft: 'ga-btn--danger-soft',
      ssoft: 'ga-btn--success-soft',
      inverse: 'ga-btn--inverse',
      gdanger: 'gx-btn--ghost-danger',
      copy: 'gx-copy',
      link: 'gx-link',
    };
    const special = kind === 'copy' || kind === 'link';
    const sm = !o.md && !special;
    const cls = ['ga-btn', KC[kind] || KC.tertiary];
    const hasLabel = Boolean(label);
    if (sm) cls.push('ga-btn--sm');
    if (o.icon && hasLabel && !special) cls.push('ga-btn--wi');
    if (o.icon && !hasLabel) cls.push('ga-btn--icon');
    if (o.full) cls.push('ga-btn--full');
    if (o.grow) cls.push('ga-btn--grow');
    if (o.ml) cls.push('ga-btn--ml');
    if (o.cls) cls.push(o.cls);
    const b = el('button', {
      type: o.submit ? 'submit' : 'button',
      class: cls.join(' '),
      'aria-label': o.aria || (hasLabel ? null : (o.tip || null)),
      title: o.tip || null,
      disabled: o.dis ? true : null,
    });
    if (o.icon) b.append(icon(o.icon, sm || special ? 14 : 16, o.spin ? 'gi-spin' : ''));
    if (hasLabel) b.append(typeof label === 'string' ? document.createTextNode(label) : label);
    if (onClick) {
      b.addEventListener('click', (ev) => {
        if (b.disabled) return;
        ev.stopPropagation();
        const res = onClick(ev, b);
        if (o.autoLoading !== false && kind !== 'copy' && res && typeof res.then === 'function') {
          U.setBtnLoading(b, true, o.busyLabel);
          const settle = () => U.setBtnLoading(b, false);
          res.then(settle, settle);
        }
      });
    }
    return b;
  },

  copyBtn(text, label, o = {}) {
    const iconOnly = Boolean(o.iconOnly);
    const base = iconOnly ? '' : (label || t('ui_ov_copy'));
    const sz = o.kind ? 16 : 14;
    const b = U.btn(base, o.kind || 'copy', async () => {
      const val = typeof text === 'function' ? await text() : text;
      const ok = await copyText(val, { quiet: !iconOnly });
      if (!ok) return;
      if (!iconOnly && !b.style.minWidth && b.offsetWidth > 0) {
        b.style.minWidth = `${b.offsetWidth}px`;
      }
      b.classList.add('is-done');
      b.innerHTML = iconOnly ? ic('check', sz) : `${ic('check', sz)}${esc(t('ui_ov_copied'))}`;
      clearTimeout(b._timer);
      b._timer = setTimeout(() => {
        b.classList.remove('is-done');
        b.innerHTML = iconOnly ? ic('copy', sz) : `${ic('copy', sz)}${esc(base)}`;
        b.style.minWidth = '';
      }, 1600);
    }, { icon: 'copy', md: Boolean(o.kind), autoLoading: false, tip: iconOnly ? (o.tip || label || t('ui_ov_copy')) : o.tip, ...o });
    return b;
  },

  chip(label, tone = 'default', o = {}) {
    const cls = `gx-chip${tone && tone !== 'default' ? ` gx-chip--${tone}` : ''}${o.mono ? ' gx-chip--mono' : ''}${o.tiny ? ' gx-chip--tiny' : ''}`;
    const c = el('span', { class: cls, title: o.tip || null });
    if (o.icon) c.append(icon(o.icon, 12));
    else if (!o.nodot) c.append(el('span', { class: 'gx-chip__dot' }));
    c.append(el('span', { class: 'gx-chip__t', text: String(label ?? '') }));
    return c;
  },

  p(text, o = {}) {
    const n = el('p', { class: `gx-p${o.fg ? ' gx-p--fg' : ''}${o.lg ? ' gx-p--lg' : ''}${o.center ? ' gx-p--center' : ''}` });
    if (o.lead !== undefined && o.lead !== null && o.lead !== '') n.append(el('b', { text: String(o.lead) }), ' ');
    if (text !== undefined && text !== null && text !== '') n.append(document.createTextNode(String(text)));
    if (o.mono !== undefined && o.mono !== null && o.mono !== '') n.append(' ', el('span', { class: 'gx-mono', text: String(o.mono) }));
    return n;
  },

  al(tone, title, text, o = {}) {
    const card = Boolean(o.card);
    const cls = `gx-al${card ? ' gx-al--card' : (o.plain ? ' gx-al--plain' : ` gx-al--${tone || 'default'}`)}${o.anim ? ' gx-al--anim' : ''}`;
    const n = el('div', { class: cls, role: tone === 'danger' ? 'alert' : 'status' });
    const ico = o.icon || TONE_ICON[tone] || TONE_ICON.default;
    if (card) n.append(el('span', { class: `gx-al__ic gx-al__ic--${tone || 'default'}`, html: ic(ico, 17) }));
    else n.append(icon(ico, 17));
    const body = el('div', { class: 'gx-al__body' });
    const hasTitle = title !== null && title !== undefined && String(title) !== '';
    const hasText = text !== null && text !== undefined && String(text) !== '';
    const txt = el('div', { class: 'gx-al__text' });
    if (hasTitle) {
      txt.append(el('b', {
        class: hasText ? 'gx-al__title gx-al__title--block' : 'gx-al__title',
        text: String(title),
      }));
    }
    if (hasText) {
      txt.append(el('span', { class: 'gx-al__desc', text: String(text) }));
    }
    body.append(txt);
    if (o.code) body.append(el('code', { class: 'gx-al__code', text: String(o.code) }));
    const btns = (o.btns || []).filter(Boolean);
    if (btns.length) body.append(el('div', { class: 'gx-al__btns' }, btns));
    if (o.extra) body.append(o.extra);
    n.append(body);
    return n;
  },

  kv(rows, o = {}) {
    const n = el('div', { class: `gx-kv${o.stack ? ' gx-kv--stack' : ''}` });
    rows.filter(Boolean).forEach((r) => {
      const v = el('span', { class: 'gx-kv__v' });
      if (r.v !== undefined && r.v !== null && r.v !== '') {
        const val = el('span', {
          class: `gx-kv__val${r.mono ? ' gx-kv__val--mono' : ''}${r.muted ? ' gx-kv__val--muted' : ''}`,
          text: String(r.v),
          title: r.tip || null,
        });
        if (r.c) val.style.color = r.c;
        v.append(val);
      }
      (r.chips || (r.chip ? [r.chip] : [])).filter(Boolean).forEach((c) => v.append(c));
      if (r.node) v.append(r.node);
      if (r.s !== undefined && r.s !== null && r.s !== '') v.append(el('span', { class: 'gx-kv__s', text: String(r.s) }));
      const row = el('div', { class: 'gx-kv__row' }, el('span', { class: 'gx-kv__k', text: String(r.k ?? '') }), v);
      const btns = (r.btns || []).filter(Boolean);
      if (btns.length) row.append(el('span', { class: 'gx-kv__btns' }, btns));
      n.append(row);
    });
    return n;
  },

  stat(rows) {
    const MARK = {
      ok: ['check', 'success'],
      bad: ['xmark', 'danger'],
      warn: ['triangle-exclamation', 'warning'],
      info: ['circle-info', 'accent'],
      off: ['minus', 'default'],
      wait: ['clock', 'default'],
    };
    const n = el('div', { class: 'gx-stat' });
    rows.filter(Boolean).forEach((r) => {
      const [ico, tone] = MARK[r.m || 'ok'] || MARK.info;
      const b = el('span', { class: 'gx-stat__b' }, el('span', { class: 'gx-stat__t', text: r.title }));
      if (r.desc) b.append(el('span', { class: 'gx-stat__s', text: r.desc }));
      if (r.code) b.append(el('code', { class: 'gx-stat__code', text: r.code }));
      const row = el('div', { class: 'gx-stat__row' },
        el('span', { class: `gx-stat__m gx-stat__m--${tone}`, html: ic(ico, 14) }), b);
      const side = [...(r.chips || []), ...(r.btns || [])].filter(Boolean);
      if (side.length) row.append(el('span', { class: 'gx-stat__side' }, side));
      n.append(row);
    });
    return n;
  },

  code(text, o = {}) {
    const n = el('div', { class: 'gx-code' });
    if (o.label) n.append(el('span', { class: 'gx-code__label', text: String(o.label) }));
    const rawStr = String(text ?? '');
    const isUrl = Boolean(o.url || (/^https?:\/\/\S+$/i.test(rawStr.trim()) && !rawStr.includes('\n')));
    const acts = [];
    if (!o.nocopy) acts.push(U.copyBtn(rawStr, o.cpLabel));
    (o.btns || []).filter(Boolean).forEach((b) => acts.push(b));
    const box = el('div', { class: 'gx-code__box' },
      el('code', { class: `gx-code__text${isUrl ? ' gx-code__text--url' : ''}`, text: rawStr }),
      acts.length ? el('div', { class: 'gx-code__btns' }, acts) : null);
    n.append(box);
    if (o.hint) n.append(el('span', { class: 'gx-code__hint', text: String(o.hint) }));
    return n;
  },

  btns(items, o = {}) {
    const n = el('div', { class: `gx-btns${o.sep ? ' gx-btns--sep' : ''}` });
    if (o.cap) n.append(el('span', { class: 'gx-btns__cap', text: o.cap }));
    n.append(el('div', {
      class: `gx-btns__row${o.center ? ' gx-btns__row--center' : ''}${o.end ? ' gx-btns__row--end' : ''}`,
    }, items.filter(Boolean)));
    return n;
  },

  seg(items, o = {}) {
    const s = el('div', {
      class: `gx-seg${o.full ? ' gx-seg--full' : ''}${o.wrap ? ' gx-seg--wrap' : ''}`,
      role: o.tabs ? 'tablist' : 'group',
      'aria-label': o.aria || o.label || null,
    });
    items.filter(Boolean).forEach((it) => {
      const lblText = String(it.label ?? '');
      const b = el('button', {
        type: 'button',
        role: o.tabs ? 'tab' : null,
        'aria-pressed': o.tabs ? null : String(Boolean(it.on)),
        'aria-selected': o.tabs ? String(Boolean(it.on)) : null,
        disabled: it.dis ? true : null,
        title: it.tip || (o.wrap && lblText ? lblText : null),
      });
      if (it.icon) b.append(icon(it.icon, 15));
      b.append(el('span', { class: 'gx-seg__t', text: lblText }));
      if (it.n !== undefined && it.n !== null && it.n !== '') {
        b.append(el('span', { class: 'gx-seg__n', text: String(it.n) }));
      }
      if (it.pick && !it.dis) b.addEventListener('click', () => it.pick());
      s.append(b);
    });
    const wrap = el('div', { class: 'gx-segwrap' }, s);
    if (!o.label && !o.hint) return wrap;
    return el('div', { class: 'gx-seg-label' },
      o.label ? el('span', { text: o.label }) : null,
      wrap,
      o.hint ? el('span', { class: 'gx-seg-hint', text: o.hint }) : null);
  },

  slide(items, o = {}) {
    const idx = Math.max(0, items.findIndex((it) => it.on));
    const s = el('div', { class: 'gx-slide', role: o.tabs ? 'tablist' : 'group', 'aria-label': o.aria || null });
    s.style.setProperty('--n', String(items.length));
    s.style.setProperty('--i', String(idx));
    s.append(el('span', { class: 'gx-slide__thumb' }));
    items.forEach((it) => {
      const b = el('button', {
        type: 'button',
        role: o.tabs ? 'tab' : null,
        'aria-selected': o.tabs ? String(Boolean(it.on)) : null,
        'aria-pressed': o.tabs ? null : String(Boolean(it.on)),
        title: it.tip || null,
      });
      if (it.icon) b.append(icon(it.icon, 15));
      b.append(document.createTextNode(it.label));
      b.addEventListener('click', () => it.pick && it.pick());
      s.append(b);
    });
    return s;
  },

  sw(title, desc, on, flip, o = {}) {
    const b = el('button', {
      type: 'button',
      class: `gx-sw${o.last ? ' gx-sw--last' : ''}${o.top ? ' gx-sw--top' : ''}`,
      role: 'switch',
      'aria-checked': String(Boolean(on)),
      disabled: o.dis ? true : null,
    },
    el('span', { class: 'gx-sw__t' }, el('span', { text: title }), desc ? el('span', { text: desc }) : null),
    el('span', { class: 'gx-track' }));
    if (flip && !o.dis) {
      b.addEventListener('click', () => {
        if (b.disabled) return;
        b.disabled = true;
        try {
          Promise.resolve(flip(!on)).finally(() => {
            b.disabled = false;
          });
        } catch (err) {
          b.disabled = false;
          throw err;
        }
      });
    }
    return b;
  },

  checkbox(label, checked, onChange, o = {}) {
    const box = el('span', { class: `gx-box${checked ? ' is-on' : ''}`, html: checked ? ic('check', 13) : '' });
    const btn = el('button', {
      type: 'button',
      class: 'gx-chklabel gx-chklabel--btn',
      role: 'checkbox',
      'aria-checked': String(Boolean(checked)),
      disabled: o.dis ? true : null,
    }, box, el('span', { text: label }));
    if (onChange && !o.dis) {
      btn.addEventListener('click', (ev) => {
        ev.stopPropagation();
        onChange(!checked);
      });
    }
    return btn;
  },

  field(label, inputNode, o = {}) {
    const l = el('label', { class: 'gx-field' });
    const lab = el('span', { class: `gx-field__l${o.right ? ' gx-field__l--split' : ''}` });
    if (o.right) {
      const left = el('span', { text: label });
      if (o.opt) left.append(el('span', { class: 'gx-opt', text: ` · ${o.opt}` }));
      lab.append(left, el('span', { class: 'gx-opt gx-num', text: o.right }));
    } else {
      lab.append(document.createTextNode(label));
      if (o.word) lab.append(' ', el('b', { text: o.word }));
      if (o.opt) lab.append(el('span', { class: 'gx-opt', text: ` · ${o.opt}` }));
    }
    l.append(lab);
    const btns = (o.btns || []).filter(Boolean);
    l.append(btns.length ? el('span', { class: 'gx-field__row' }, inputNode, btns) : inputNode);
    if (o.hint !== undefined && o.hint !== null) {
      const hNode = el('span', { class: `gx-hint${o.bad ? ' gx-hint--bad' : ''}`, text: o.hint });
      l.append(hNode);
      l._hint = hNode;
    }
    return l;
  },

  input(o = {}) {
    const tag = o.tag || 'input';
    const inp = el(tag, {
      class: `gx-input${o.mono ? ' gx-input--mono' : ''}${o.lg ? ' gx-input--lg' : ''}${o.num ? ' gx-input--num' : ''}`,
      type: tag === 'textarea' || tag === 'select' ? null : (o.type || 'text'),
      placeholder: o.ph || null,
      inputmode: o.im || null,
      autocomplete: o.ac || 'off',
      spellcheck: tag === 'select' ? null : 'false',
      maxlength: o.max || null,
      rows: o.rows || null,
      'aria-invalid': o.bad ? 'true' : null,
      disabled: o.dis ? true : null,
      'aria-label': o.aria || null,
      id: o.id || null,
    });
    if (o.value !== undefined && o.value !== null) inp.value = String(o.value);
    if (o.onInput) inp.addEventListener('input', () => o.onInput(inp.value, inp));
    if (o.onEnter && tag !== 'textarea') {
      inp.addEventListener('keydown', (ev) => {
        if (ev.key === 'Enter') {
          ev.preventDefault();
          o.onEnter(inp.value, inp);
        }
      });
    }
    return inp;
  },

  select(options, value, onChange, o = {}) {
    const sel = U.input({ ...o, tag: 'select' });
    options.forEach((op) => sel.append(el('option', { value: op.v, text: op.l })));
    if (value !== undefined && value !== null) sel.value = String(value);
    if (onChange) sel.addEventListener('change', () => onChange(sel.value, sel));
    return sel;
  },

  radio(items, o = {}) {
    const n = el('div', { class: 'gx-radio', role: 'radiogroup', 'aria-label': o.aria || null });
    items.filter(Boolean).forEach((it) => {
      const titleSpan = el('span', { class: 'gx-radio__t' }, el('span', { text: it.title }), ...(it.chips || []));
      const b = el('button', {
        type: 'button',
        class: 'gx-radio__i',
        role: 'radio',
        'aria-checked': String(Boolean(it.on)),
      },
      el('span', { class: 'gx-radio__o' }),
      el('span', { class: 'gx-radio__b' },
        titleSpan,
        it.desc ? el('span', { class: 'gx-radio__d', text: it.desc }) : null));
      if (it.pick && !it.dis) b.addEventListener('click', () => it.pick());
      n.append(b);
    });
    return n;
  },

  cards(items, o = {}) {
    const n = el('div', { class: `gx-cards${o.quad ? ' gx-cards--quad' : ''}` });
    if (o.cols) n.style.gridTemplateColumns = o.cols;
    items.filter(Boolean).forEach((c) => {
      const card = el('div', {
        class: `gx-tc${c.open ? ' is-open' : ''}${c.cur ? ' is-cur' : ''}${c.danger ? ' is-danger' : ''}${c.dim ? ' is-dim' : ''}`,
      });
      const head = el('div', { class: 'gx-tc__head' });
      if (c.icon) {
        head.append(el('span', {
          class: `gx-tc__ic${c.iconTone ? ` gx-tc__ic--${c.iconTone}` : ''}`,
          html: ic(c.icon, 17),
        }));
      }
      head.append(
        el('span', { class: 'gx-tc__tt' },
          el('span', { class: 'gx-tc__title', text: c.title }),
          c.sub ? el('span', { class: `gx-tc__sub${c.mono ? ' gx-tc__sub--mono' : ''}`, text: c.sub, title: c.subTip || c.sub }) : null),
        ...(c.chipsR || []).filter(Boolean),
      );
      card.append(head);
      if (c.desc) card.append(el('div', { class: 'gx-tc__desc', text: c.desc }));
      if ((c.chips || []).filter(Boolean).length) {
        card.append(el('div', { class: 'gx-tc__chips' }, c.chips.filter(Boolean)));
      }
      const rows = (c.rows || []).filter(Boolean);
      if (rows.length) {
        card.append(el('div', { class: 'gx-tc__rows' }, rows.map((r) => el('div', { class: 'gx-tc__r' },
          el('span', { text: r.k }),
          el('span', { class: r.mono ? 'gx-mono' : '', text: r.v })))));
      }
      if (c.extra) card.append(c.extra);
      const btns = (c.btns || []).filter(Boolean);
      if (btns.length) {
        card.append(el('div', { class: 'gx-tc__btns', onclick: (ev) => ev.stopPropagation() }, btns));
      }
      if (c.open) card.addEventListener('click', () => c.open());
      n.append(card);
    });
    return n;
  },

  tiles(items, o = {}) {
    const n = el('div', { class: `gx-tiles${o.kpi4 ? ' gx-tiles--kpi4' : ''}` });
    if (o.min && !o.kpi4) n.style.setProperty('--tile-min', o.min);
    items.filter(Boolean).forEach((x) => {
      const k = el('div', { class: 'gx-tile__k' });
      if (x.icon) k.append(icon(x.icon, 14));
      k.append(document.createTextNode(x.k));
      const tile = el('div', { class: `gx-tile${x.tone ? ` gx-tile--${x.tone}` : ''}` },
        k,
        el('div', { class: `gx-tile__v${x.big ? ' gx-tile__v--big' : ''}${x.mono ? ' gx-tile__v--mono' : ''}`, text: String(x.v ?? '—') }));
      if (x.s) tile.append(el('div', { class: 'gx-tile__s', text: x.s }));
      if (x.extra) tile.append(x.extra);
      n.append(tile);
    });
    return n;
  },

  table(head, rows, o = {}) {
    const H = head.map((hItem) => (typeof hItem === 'string' ? { label: hItem, al: 'left' } : { label: hItem.label || '', al: hItem.al || 'left' }));
    if (!rows || !rows.length) {
      return U.empty(o.emptyIcon || 'circle-info', o.empty || t('ui_no_data'), o.emptyDesc || '');
    }
    const cellOf = (c0, j) => {
      const c = (typeof c0 === 'string' || typeof c0 === 'number') ? { text: String(c0) } : (c0 || {});
      return { ...c, al: c.al || H[j].al };
    };
    const renderCell = (c, holder) => {
      if (c.text !== undefined && c.text !== null && c.text !== '') {
        const tx = el('span', {
          class: `gx-tbl__t${c.b ? ' gx-tbl__t--b' : ''}${c.mono ? ' gx-tbl__t--mono' : ''}${c.nowrap ? ' gx-tbl__t--nowrap' : ''}`,
          text: String(c.text),
          title: c.tip || (c.nowrap ? String(c.text) : null),
        });
        if (c.col) tx.style.color = c.col;
        holder.append(tx);
      }
      if (c.node) holder.append(c.node);
      if (c.chip) holder.append(c.chip);
      if (c.bar) {
        const bar = el('span', { class: `gx-bar${c.bar.tone ? ` gx-bar--${c.bar.tone}` : ''}` }, el('span'));
        bar.firstChild.style.width = `${Math.max(0, Math.min(100, Number(c.bar.pct) || 0))}%`;
        holder.append(bar);
      }
      if (c.sub) holder.append(el('span', { class: 'gx-tbl__s', text: c.sub }));
      const btns = (c.btns || []).filter(Boolean);
      if (btns.length) holder.append(el('span', { class: 'gx-tbl__btns', onclick: (ev) => ev.stopPropagation() }, btns));
    };

    const minWNum = o.minW ? parseInt(String(o.minW), 10) : 0;
    const isTabletCompact = !isPhone() && typeof window !== 'undefined' && (
      (window.innerWidth <= 1024 && minWNum > 620)
      || (window.innerWidth <= 1260 && minWNum >= 680)
    );

    if ((isPhone() || isTabletCompact) && !o.keepGrid) {
      const n = el('div', { class: `gx-ptbl${isTabletCompact ? ' gx-ptbl--tablet' : ''}` });
      rows.filter(Boolean).forEach((r) => {
        const row = el('div', { class: `gx-ptbl__r${r.dim ? ' is-dim' : ''}` });
        const c0 = r.cells.length >= 2 ? cellOf(r.cells[0], 0) : null;
        const mergeLeadingCtrl = Boolean(
          H.length >= 2
          && !H[0].label
          && c0
          && c0.node
          && !c0.text
          && !c0.chip
          && !(c0.btns || []).length,
        );
        r.cells.forEach((rawCell, j) => {
          if (mergeLeadingCtrl && j === 1) return;
          if (mergeLeadingCtrl && j === 0) {
            const c1 = cellOf(r.cells[1], 1);
            const cell = el('div', { class: 'gx-ptbl__c gx-ptbl__c--first gx-ptbl__c--checkhead' });
            const ctrlWrap = el('span', { class: 'gx-ptbl__leadctrl' });
            renderCell(c0, ctrlWrap);
            const titleWrap = el('span', { class: 'gx-ptbl__v' });
            renderCell(c1, titleWrap);
            cell.append(ctrlWrap, titleWrap);
            row.append(cell);
            return;
          }
          const c = cellOf(rawCell, j);
          const btnsOnly = Boolean((c.btns || []).length && !c.text && !c.node && !c.chip);
          const cell = el('div', { class: `gx-ptbl__c${j === 0 ? ' gx-ptbl__c--first' : ''}${btnsOnly ? ' gx-ptbl__c--btns' : ''}` });
          if (j !== 0 && !btnsOnly && H[j].label) cell.append(el('span', { class: 'gx-ptbl__k', text: H[j].label }));
          const v = el('span', { class: 'gx-ptbl__v' });
          renderCell(c, v);
          if (!v.childNodes.length) return;
          cell.append(v);
          row.append(cell);
        });
        if (r.click) {
          row.style.cursor = 'pointer';
          row.addEventListener('click', r.click);
        }
        n.append(row);
      });
      return n;
    }

    const n = el('div', { class: `gx-tbl${o.compact ? ' gx-tbl--compact' : ''}${o.cls ? ` ${o.cls}` : ''}` });
    n.style.setProperty('--cols', o.cols || `repeat(${H.length}, minmax(0, 1fr))`);
    if (o.minW) n.style.setProperty('--minw', o.minW);
    if (!o.noHead) {
      n.append(el('div', { class: 'gx-tbl__h' }, H.map((hCol) => {
        const s = el('span', { text: hCol.label });
        s.style.textAlign = hCol.al;
        return s;
      })));
    }
    rows.filter(Boolean).forEach((r) => {
      const row = el('div', { class: `gx-tbl__r${r.dim ? ' is-dim' : ''}${r.click ? ' is-click' : ''}` });
      r.cells.forEach((c0, j) => {
        const c = cellOf(c0, j);
        const cell = el('span', { class: `gx-tbl__c${c.al === 'right' ? ' gx-tbl__c--r' : (c.al === 'center' ? ' gx-tbl__c--c' : '')}` });
        renderCell(c, cell);
        row.append(cell);
      });
      if (r.click) row.addEventListener('click', r.click);
      n.append(row);
    });
    return n;
  },

  empty(ico, title, text, o = {}) {
    const n = el('div', { class: 'gx-empty' },
      el('span', { class: `gx-empty__ic${o.tone && o.tone !== 'accent' ? ` gx-empty__ic--${o.tone}` : ''}`, html: ic(ico, 22) }),
      el('div', { class: 'gx-empty__t', text: title }));
    if (text) n.append(el('div', { class: 'gx-empty__x', text }));
    const btns = (o.btns || []).filter(Boolean);
    if (btns.length) n.append(el('div', { class: 'gx-empty__btns' }, btns));
    return n;
  },

  sec(title, desc, blocks, o = {}) {
    const n = el('section', {
      class: `${o.plain ? 'gx-plain' : 'gx-card'}${o.span ? ' gx-card--span' : ''}`,
      id: o.id || null,
    });
    if (title) {
      const tt = el('div', { class: 'gx-card__tt' },
        el('div', { class: 'gx-card__titlerow' },
          el('h2', { class: 'gx-h2', text: title }),
          ...(o.chips || []).filter(Boolean)));
      if (desc) tt.append(el('div', { class: 'gx-desc', text: desc }));
      const lead = el('div', { class: 'gx-card__lead' });
      if (o.icon) {
        lead.append(el('span', {
          class: `gx-card__ic${o.iconTone ? ` gx-card__ic--${o.iconTone}` : ''}`,
          html: ic(o.icon, 18),
        }));
      }
      lead.append(tt);
      const head = el('div', { class: 'gx-card__head' }, lead);
      const acts = (o.acts || []).filter(Boolean);
      if (acts.length) head.append(el('div', { class: 'gx-card__acts' }, acts));
      n.append(head);
    }
    (blocks || []).flat().filter(Boolean).forEach((b) => n.append(b));
    return n;
  },

  row(secs, o = {}) {
    const n = el('div', { class: `gx-row${o.full ? ' gx-row--full' : ''}${o.stretch ? ' gx-row--stretch' : ''}` });
    if (o.min) n.style.setProperty('--row-min', o.min);
    secs.filter(Boolean).forEach((s) => n.append(s));
    return n;
  },

  term(text, o = {}) {
    const content = String(text || '').trim() || '—';
    const wrap = el('div', { class: 'gx-term' });
    if (o.title || !o.noHead) {
      wrap.append(el('div', { class: 'gx-term__head' },
        el('span', { text: o.title || 'stdout' }),
        content !== '—' ? U.copyBtn(content, o.copyLabel) : null));
    }
    wrap.append(el('pre', { class: `gx-term__pre${o.tall ? ' gx-term__pre--tall' : ''}`, text: content }));
    return wrap;
  },

  qrBox(svgRaw, caption = '') {
    const s = String(svgRaw || '').trim();
    const box = el('div', { class: 'gx-qrart' });
    const startIdx = s.indexOf('<svg');
    const endIdx = s.lastIndexOf('</svg>');
    let mounted = false;
    if (startIdx !== -1 && endIdx > startIdx) {
      try {
        const svgOnly = s.slice(startIdx, endIdx + 6);
        const doc = new DOMParser().parseFromString(svgOnly, 'image/svg+xml');
        const root = doc && doc.documentElement;
        if (root && root.tagName.toLowerCase() === 'svg' && !doc.querySelector('parsererror')) {
          const SAFE_TAGS = new Set(['svg', 'g', 'defs', 'rect', 'path', 'use', 'title', 'desc']);
          const SAFE_ATTRS = new Set([
            'viewbox', 'width', 'height', 'x', 'y', 'd', 'fill', 'stroke', 'id',
            'href', 'xlink:href', 'transform', 'shape-rendering', 'xmlns', 'xmlns:xlink',
          ]);
          const NS = 'http://www.w3.org/2000/svg';
          const remapColor = (v) => {
            const lc = String(v || '').trim().toLowerCase();
            if (lc === '#ffffff' || lc === '#fff' || lc === 'white') return 'var(--qr-paper)';
            if (lc === '#000000' || lc === '#000' || lc === 'black') return 'var(--qr-ink)';
            return v;
          };
          const cloneSafe = (node) => {
            const tag = node.localName ? node.localName.toLowerCase() : '';
            if (!SAFE_TAGS.has(tag)) return null;
            const out = document.createElementNS(NS, tag);
            Array.from(node.attributes || []).forEach((attr) => {
              const nm = attr.name.toLowerCase();
              if (!SAFE_ATTRS.has(nm)) return;
              let val = attr.value;
              if ((nm === 'href' || nm === 'xlink:href') && !val.startsWith('#')) return;
              if (nm === 'fill' || nm === 'stroke') val = remapColor(val);
              out.setAttribute(attr.name, val);
            });
            Array.from(node.childNodes || []).forEach((ch) => {
              if (ch.nodeType === 1) {
                const sub = cloneSafe(ch);
                if (sub) out.append(sub);
              }
            });
            return out;
          };
          const cleanSvg = cloneSafe(root);
          if (cleanSvg) {
            box.append(cleanSvg);
            mounted = true;
          }
        }
      } catch (e) {
        mounted = false;
      }
    }
    if (!mounted) {
      box.append(el('span', { class: 'gx-small', text: t('ui_qr_unavailable') }));
    }
    return el('div', { class: 'gx-qrbox' }, box, caption ? el('span', { text: caption }) : null);
  },

  // Inline SVG traffic bar chart supporting both stats.py series objects ({ step, end, values, peak })
  // and 24-bucket user arrays ([0, 12, ...]).
  trafficChart(serInput, o = {}) {
    let vals = [];
    let endSec = Math.floor(Date.now() / 1000);
    let stepSec = 3600;
    if (Array.isArray(serInput)) {
      vals = serInput;
      stepSec = 3600;
    } else if (serInput && Array.isArray(serInput.values)) {
      vals = serInput.values;
      endSec = Number(serInput.end) || endSec;
      stepSec = Number(serInput.step) || 1800;
    }
    if (!vals.length) {
      return el('div', { class: 'gx-small', text: t('ui_ov_slices_empty') });
    }

    const n = vals.length;
    const H = 56;
    const SLOT = 5;
    const W = n * SLOT;
    const numeric = vals.filter((v) => v !== null && v !== undefined).map((v) => Number(v) || 0);
    const top = Math.max(...numeric, 0);
    const pad2 = (x) => String(x).padStart(2, '0');
    const hhmm = (sec) => {
      const d = new Date(sec * 1000);
      return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
    };

    const rects = vals.map((v, i) => {
      const x = i * SLOT;
      const bucketTs = endSec - (n - i) * stepSec;
      if (v === null || v === undefined) {
        return `<rect x="${x}" y="0" width="${SLOT - 1}" height="${H}" rx="1" fill="var(--muted)" opacity="0.14"><title>${esc(hhmm(bucketTs))} — ${esc(t('ui_lib_chart_gap'))}</title></rect>`;
      }
      const numVal = Number(v) || 0;
      const barH = top > 0 && numVal > 0 ? Math.max(2, (numVal / top) * (H - 3)) : 1.2;
      const y = (H - barH).toFixed(2);
      const op = numVal > 0 ? '0.9' : '0.28';
      return `<rect x="${x}" y="${y}" width="${SLOT - 1.2}" height="${barH.toFixed(2)}" rx="1.1" fill="var(--accent)" opacity="${op}"><title>${esc(hhmm(bucketTs))} — ${esc(fmtNum(numVal))}</title></rect>`;
    });

    const svgHtml = `<svg class="gx-chartsvg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" style="height:${o.height || 92}px">${rects.join('')}</svg>`;
    const startTs = endSec - n * stepSec;
    const midTs = endSec - Math.floor(n / 2) * stepSec;

    const box = el('div', { class: 'gx-chartbox' });
    if (o.title || o.meta || top > 0) {
      box.append(el('div', { class: 'gx-chartbox__head' },
        el('span', { text: `${o.title || ''}${top > 0 ? `${o.title ? ' · ' : ''}${t('ui_lib_chart_max', fmtNum(top))}` : ''}` }),
        o.meta ? el('span', { text: o.meta }) : null));
    }
    const svgHolder = el('div', { html: svgHtml });
    box.append(svgHolder);
    box.append(el('div', { class: 'gx-chartbox__axis' },
      el('span', { text: hhmm(startTs) }),
      el('span', { text: hhmm(midTs) }),
      el('span', { text: hhmm(endSec) })));
    return box;
  },

  analyticsChart(ser, o = {}) {
    const totals = (ser && Array.isArray(ser.total)) ? ser.total : [];
    if (!totals.length) {
      return el('div', { class: 'gx-small', text: t('ui_ov_an_empty') });
    }
    const cachedArr = Array.isArray(ser.cached) ? ser.cached : [];
    const sniArr = Array.isArray(ser.sni) ? ser.sni : [];
    const blkArr = Array.isArray(ser.blocked) ? ser.blocked : [];
    const n = totals.length;
    const endSec = Number(ser.end) || Math.floor(Date.now() / 1000);
    const stepSec = Math.max(1, Number(ser.step) || 1800);
    const top = Math.max(Number(ser.peak) || 0, ...totals.map((v) => Math.max(0, Number(v) || 0)), 0);
    const is7d = o.window === '7d' || stepSec >= 7200;

    const pad2 = (x) => String(x).padStart(2, '0');
    const fmtTick = (sec, full = false) => {
      const dt = new Date(sec * 1000);
      const hm = `${pad2(dt.getHours())}:${pad2(dt.getMinutes())}`;
      if (!is7d) return hm;
      const dm = getLang() === 'en'
        ? `${pad2(dt.getMonth() + 1)}/${pad2(dt.getDate())}`
        : `${pad2(dt.getDate())}.${pad2(dt.getMonth() + 1)}`;
      return full ? `${dm} ${hm}` : dm;
    };

    const SVG_NS = 'http://www.w3.org/2000/svg';
    const svgEl = (tag, attrs = {}) => {
      const node = document.createElementNS(SVG_NS, tag);
      Object.entries(attrs).forEach(([k, v]) => node.setAttribute(k, String(v)));
      return node;
    };

    const H = 64;
    const GAP = 1.6;
    const BAR_W = 4.4;
    const SLOT = BAR_W + GAP;
    const W = Math.max(BAR_W, n * SLOT - GAP);
    const svg = svgEl('svg', {
      class: 'gx-chartsvg gx-ov-chartsvg',
      viewBox: `0 0 ${W.toFixed(2)} ${H}`,
      preserveAspectRatio: 'none',
      role: 'img',
    });

    for (let i = 0; i < n; i += 1) {
      const x = i * SLOT;
      const tot = Math.max(0, Number(totals[i]) || 0);
      const blk = Math.min(tot, Math.max(0, Number(blkArr[i]) || 0));
      const sni = Math.min(Math.max(0, tot - blk), Math.max(0, Number(sniArr[i]) || 0));
      const cac = Math.min(Math.max(0, tot - blk - sni), Math.max(0, Number(cachedArr[i]) || 0));
      const baseCount = Math.max(0, tot - blk - sni);
      const bucketTs = endSec - (n - i) * stepSec;

      const g = svgEl('g');
      const tip = svgEl('title');
      tip.textContent = `${fmtTick(bucketTs, true)} — ${t('ui_ov_tt_total', fmtNum(tot))} · ${t('ui_ov_tt_cache', fmtNum(cac))} · ${t('ui_ov_tt_sni', fmtNum(sni))} · ${t('ui_ov_tt_blk', fmtNum(blk))}`;
      g.append(tip);

      if (tot <= 0 || top <= 0) {
        g.append(svgEl('rect', {
          x: x.toFixed(2),
          y: (H - 1.5).toFixed(2),
          width: BAR_W.toFixed(2),
          height: '1.50',
          rx: 0,
          class: 'gx-ov-bar--idle',
        }));
      } else {
        const totalH = Math.max(2.5, (tot / top) * (H - 2));
        const baseH = baseCount > 0 ? (baseCount / tot) * totalH : 0;
        const sniH = sni > 0 ? Math.max(1.6, (sni / tot) * totalH) : 0;
        const blkH = blk > 0 ? Math.max(1.6, (blk / tot) * totalH) : 0;
        const sumH = baseH + sniH + blkH;
        const scale = sumH > totalH && sumH > 0 ? (totalH / sumH) : 1;
        const hBase = baseH * scale;
        const hSni = sniH * scale;
        const hBlk = blkH * scale;
        const segs = [];
        if (hBase > 0.2) segs.push({ h: hBase, cls: 'gx-ov-bar--base' });
        if (hSni > 0.2) segs.push({ h: hSni, cls: 'gx-ov-bar--sni' });
        if (hBlk > 0.2) segs.push({ h: hBlk, cls: 'gx-ov-bar--blk' });
        let curY = H;
        segs.forEach((seg, sIdx) => {
          curY -= seg.h;
          const overlap = sIdx > 0 ? 0.25 : 0;
          const drawH = Math.min(H - curY, seg.h + overlap);
          g.append(svgEl('rect', {
            x: x.toFixed(2),
            y: curY.toFixed(2),
            width: BAR_W.toFixed(2),
            height: drawH.toFixed(2),
            rx: 0,
            class: seg.cls,
          }));
        });
      }
      // Seamless hit target covering [0, W] without overhanging chart edges
      const hitX = i === 0 ? 0 : (x - GAP / 2);
      const hitW = n === 1
        ? W
        : ((i === 0 || i === n - 1) ? (BAR_W + GAP / 2) : SLOT);
      g.append(svgEl('rect', {
        x: hitX.toFixed(2),
        y: 0,
        width: hitW.toFixed(2),
        height: H,
        class: 'gx-ov-bar--hit',
      }));
      svg.append(g);
    }

    const startTs = endSec - n * stepSec;
    const midTs = endSec - Math.floor(n / 2) * stepSec;
    const box = el('div', { class: 'gx-chartbox gx-ov-chart' });
    if (o.title || o.meta || top > 0) {
      box.append(el('div', { class: 'gx-chartbox__head' },
        el('span', { text: `${o.title || ''}${top > 0 ? `${o.title ? ' · ' : ''}${t('ui_lib_chart_max', fmtNum(top))}` : ''}` }),
        o.meta ? el('span', { text: o.meta }) : null));
    }
    box.append(svg);
    box.append(el('div', { class: 'gx-chartbox__axis' },
      el('span', { text: fmtTick(startTs) }),
      el('span', { text: fmtTick(midTs) }),
      el('span', { text: fmtTick(endSec) })));
    return box;
  },

  sparkline(values, o = {}) {
    const arr = Array.isArray(values) && values.length ? values.map((v) => Math.max(0, Number(v) || 0)) : new Array(24).fill(0);
    const n = arr.length;
    const H = 22;
    const SLOT = 4;
    const W = n * SLOT;
    const top = Math.max(...arr, 0);
    const bars = arr.map((v, i) => {
      const hVal = top > 0 && v > 0 ? Math.max(2.5, (v / top) * (H - 2)) : 1.5;
      const y = (H - hVal).toFixed(1);
      const op = v > 0 ? '0.88' : '0.22';
      return `<rect x="${i * SLOT}" y="${y}" width="2.8" height="${hVal.toFixed(1)}" rx="0.8" fill="${o.color || 'var(--accent)'}" opacity="${op}"/>`;
    }).join('');
    return el('span', {
      class: 'gx-sparkwrap',
      title: top > 0 ? t('ui_lib_chart_max', fmtNum(top)) : t('ui_no_data'),
      html: `<svg class="gx-sparksvg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true">${bars}</svg>`,
    });
  },

  readFogState(key, fallback = false) {
    if (!key) return Boolean(fallback);
    try {
      const v = localStorage.getItem(`godns-fog:${key}`);
      if (v === '1') return true;
      if (v === '0') return false;
    } catch (e) { /* private browsing */ }
    return Boolean(fallback);
  },

  writeFogState(key, isOpen) {
    if (!key) return;
    try {
      localStorage.setItem(`godns-fog:${key}`, isOpen ? '1' : '0');
    } catch (e) { /* private browsing */ }
  },

  fogBox(storageKey, contentEl, opts = {}) {
    const o = opts || {};
    const limit = Math.max(1, Number(o.limit) || 4);
    const collapsedHeight = String(o.collapsedHeight || '184px');
    const surface = o.surface === 'tile' ? 'tile' : 'card';
    let isOpen = U.readFogState(storageKey, Boolean(o.defaultOpen));
    let lastCount = null;

    const resolveCount = (explicit) => {
      if (explicit !== undefined && explicit !== null) return Math.max(0, Number(explicit) || 0);
      if (typeof o.totalCount === 'function') return Math.max(0, Number(o.totalCount()) || 0);
      if (typeof o.totalCount === 'number') return Math.max(0, o.totalCount);
      return (contentEl && contentEl.childElementCount) || 0;
    };

    const inner = el('div', { class: 'gx-fog__inner' }, contentEl || null);
    const mask = el('div', { class: 'gx-fog__mask', 'aria-hidden': 'true' });
    const viewport = el('div', { class: 'gx-fog__vp' }, inner, mask);
    if (collapsedHeight && collapsedHeight !== '184px' && viewport.style && viewport.style.setProperty) {
      viewport.style.setProperty('--fog-h', collapsedHeight);
    }

    const btnText = el('span', { class: 'gx-fog__btntxt' });
    const btnIcon = el('span', { class: 'gx-fog__btnic', 'aria-hidden': 'true' });
    const toggleBtn = el('button', {
      type: 'button',
      class: 'gx-fog__btn',
      'aria-expanded': String(isOpen),
    }, btnText, btnIcon);
    const bar = el('div', { class: 'gx-fog__bar' }, toggleBtn);

    const wrap = el('div', {
      class: 'gx-fog',
      'data-surface': surface,
      'data-fog-key': storageKey || null,
    }, viewport, bar);

    const paint = (nextCount) => {
      const cnt = nextCount !== undefined ? Math.max(0, Number(nextCount) || 0) : resolveCount(lastCount);
      lastCount = cnt;
      const isShort = cnt <= limit;
      const expanded = !isShort && isOpen;
      wrap.classList.toggle('is-short', isShort);
      wrap.classList.toggle('is-open', expanded);
      mask.hidden = isShort || expanded;
      bar.hidden = isShort;
      toggleBtn.setAttribute('aria-expanded', String(expanded));
      btnText.textContent = expanded ? t('ui_fog_collapse') : t('ui_fog_show_all', fmtNum(cnt));
      btnIcon.textContent = '';
      btnIcon.append(icon(expanded ? 'chevron-up' : 'chevron-down', 13));
    };

    toggleBtn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      isOpen = !isOpen;
      U.writeFogState(storageKey, isOpen);
      paint(lastCount);
      if (typeof o.onToggle === 'function') o.onToggle(isOpen);
    });

    wrap.sync = (nextTotalCount) => {
      const cnt = nextTotalCount !== undefined ? nextTotalCount : resolveCount(undefined);
      paint(cnt);
    };
    wrap.setOpen = (nextOpen, setOpts = {}) => {
      isOpen = Boolean(nextOpen);
      if (setOpts.persist !== false) U.writeFogState(storageKey, isOpen);
      paint(lastCount);
    };
    wrap.isOpen = () => isOpen;

    paint(resolveCount(undefined));
    return wrap;
  },

  sniSparkline(series, opts = {}) {
    const o = opts || {};
    const SVG_NS = 'http://www.w3.org/2000/svg';
    const svgEl = (tag, attrs = {}) => {
      const node = document.createElementNS(SVG_NS, tag);
      Object.entries(attrs).forEach(([k, v]) => node.setAttribute(k, String(v)));
      return node;
    };

    const wrap = el('span', { class: `gx-snispark${o.cls ? ` ${o.cls}` : ''}` });
    if (o.width && wrap.style && wrap.style.setProperty) wrap.style.setProperty('--snispark-w', String(o.width));
    if (o.height && wrap.style && wrap.style.setProperty) wrap.style.setProperty('--snispark-h', String(o.height));

    const draw = (rawSeries, nextOpts = {}) => {
      const curOpts = { ...o, ...nextOpts };
      const arr = Array.isArray(rawSeries) && rawSeries.length
        ? rawSeries.map((v) => Math.max(0, Number(v) || 0))
        : new Array(24).fill(0);
      const n = arr.length;
      const H = 20;
      const GAP = 1.2;
      const BAR_W = 2.8;
      const SLOT = BAR_W + GAP;
      const W = Math.max(BAR_W, n * SLOT - GAP);
      const top = Math.max(...arr, 0);
      const sum = arr.reduce((a, b) => a + b, 0);

      const svg = svgEl('svg', {
        class: 'gx-snispark__svg',
        viewBox: `0 0 ${W.toFixed(2)} ${H}`,
        preserveAspectRatio: 'none',
        role: 'img',
        'aria-label': curOpts.label || 'SNI',
      });
      svg.append(svgEl('rect', {
        x: 0,
        y: (H - 1).toFixed(2),
        width: W.toFixed(2),
        height: '1.00',
        rx: 0,
        class: 'gx-snispark__base',
      }));

      for (let i = 0; i < n; i += 1) {
        const val = arr[i];
        const x = i * SLOT;
        const g = svgEl('g');
        const tip = svgEl('title');
        tip.textContent = val > 0 ? fmtBytes(val) : fmtBytes(0);
        g.append(tip);
        if (top > 0 && val > 0) {
          const barH = Math.max(2.2, (val / top) * (H - 1.5));
          g.append(svgEl('rect', {
            x: x.toFixed(2),
            y: (H - barH).toFixed(2),
            width: BAR_W.toFixed(2),
            height: barH.toFixed(2),
            rx: 0,
            class: 'gx-snispark__bar',
          }));
        } else {
          g.append(svgEl('rect', {
            x: x.toFixed(2),
            y: (H - 1.5).toFixed(2),
            width: BAR_W.toFixed(2),
            height: '1.50',
            rx: 0,
            class: 'gx-snispark__bar--idle',
          }));
        }
        svg.append(g);
      }

      wrap.textContent = '';
      wrap.append(svg);
      wrap.classList.toggle('is-idle', top <= 0);
      wrap.title = top > 0
        ? t('ui_snispark_peak', fmtBytes(top), fmtBytes(sum))
        : (curOpts.emptyTip || t('ui_no_data'));
    };

    wrap.update = (nextSeries, nextOpts) => draw(nextSeries, nextOpts);
    draw(series);
    return wrap;
  },

  neighboursStrip(components) {
    const foreign = (Array.isArray(components) ? components : [])
      .filter((c) => c && !c.loopback_only && c.id !== 'godns' && c.kind !== 'self');
    if (!foreign.length) {
      return U.al('success', t('ui_nbr_clean_title'), t('ui_nbr_clean_desc'), { icon: 'shield-check' });
    }
    const grid = el('div', { class: 'gx-nbrs' });
    foreign.forEach((comp) => {
      const active = comp.active !== false;
      const card = el('div', { class: 'gx-nbr' },
        el('div', { class: 'gx-nbr__top' },
          el('span', { class: `gx-nbr__dot${active ? ' is-on' : ''}` }),
          el('span', { class: 'gx-nbr__name', text: comp.name || comp.id || '—' }),
          U.chip(
            active ? t('ui_nbr_active') : t('ui_nbr_inactive'),
            active ? 'success' : 'default',
            { tiny: true, nodot: true },
          )));
      if (comp.domain && comp.domain !== '-') {
        card.append(el('div', { class: 'gx-nbr__meta', text: String(comp.domain) }));
      }
      const rawSummary = (comp.summary && comp.summary !== '-') ? String(comp.summary) : '';
      const extPorts = Array.isArray(comp.ports)
        ? comp.ports.filter((p) => p && !['127.0.0.1', '::1', '[::1]', 'localhost'].includes(String(p.ip || '').trim().toLowerCase()))
        : [];
      const fullTip = rawSummary || (
        extPorts.length
          ? extPorts.map((p) => `${p.ip}:${p.port}${p.proto === 'udp' ? '/udp' : ''}${p.process ? ` (${p.process})` : ''}`).join(', ')
          : ''
      );
      const portLabels = extractNeighbourPorts(comp);
      if (portLabels.length) {
        const MAX_CHIPS = 8;
        const shown = portLabels.slice(0, MAX_CHIPS);
        const extraN = portLabels.length - shown.length;
        const chipsRow = el('div', { class: 'gx-nbr__ports', title: fullTip || null },
          ...shown.map((pTag) => U.chip(pTag, pTag === ':443' ? 'warning' : 'default', {
            tiny: true,
            mono: true,
            nodot: true,
            tip: fullTip || pTag,
          })),
          extraN > 0 ? U.chip(`+${extraN}`, 'default', { tiny: true, mono: true, nodot: true, tip: fullTip }) : null);
        card.append(chipsRow);
      } else {
        card.append(el('div', { class: 'gx-nbr__meta', text: t('ui_nbr_no_ext_ports') }));
      }
      grid.append(card);
    });
    return grid;
  },
};

// ── Layer Stack: Sheets, Dialogs, Typed Confirm, Command Palette ────────
const layerStack = [];
const FOCUSABLE_SEL = 'button:not([disabled]), [href], input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

function attachFocusTrap(container) {
  const onKeyDown = (ev) => {
    if (ev.key !== 'Tab') return;
    const focusables = Array.from(container.querySelectorAll(FOCUSABLE_SEL))
      .filter((n) => n.offsetParent !== null && !n.closest('[hidden]'));
    if (!focusables.length) return;
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    if (ev.shiftKey && document.activeElement === first) {
      ev.preventDefault();
      last.focus();
    } else if (!ev.shiftKey && document.activeElement === last) {
      ev.preventDefault();
      first.focus();
    }
  };
  container.addEventListener('keydown', onKeyDown);
  return () => container.removeEventListener('keydown', onKeyDown);
}

function restoreFocus(node) {
  if (node && node.isConnected && typeof node.focus === 'function') {
    try { node.focus(); } catch (e) { /* ignore */ }
  }
}

function pushLayer(entry) {
  layerStack.push(entry);
  return entry;
}

function dropLayer(entry) {
  const idx = layerStack.indexOf(entry);
  if (idx >= 0) layerStack.splice(idx, 1);
}

export const hasOpenModal = () => layerStack.length > 0;

export function closeTopLayer() {
  const top = layerStack[layerStack.length - 1];
  if (!top || top.noClose) return false;
  top.close(null);
  return true;
}

export function closeAllLayers() {
  [...layerStack].reverse().forEach((l) => {
    if (l.close) l.close(null);
  });
}

export function openDialog(o = {}) {
  const prevFocus = document.activeElement;
  const size = o.size || 'sm';
  const tone = o.tone || 'accent';
  const bd = el('div', { class: 'gx-dlg-bd' });
  const box = el('div', {
    class: `gx-dlg${o.stack ? ' gx-dlg--stack' : ''}`,
    role: o.alert ? 'alertdialog' : 'dialog',
    'aria-modal': 'true',
    'aria-label': o.title || null,
  });
  box.style.setProperty('--dlg-w', { sm: '440px', md: '560px', lg: '780px' }[size] || size);
  const detachTrap = attachFocusTrap(box);

  const entry = { kind: 'dialog', el: bd, noClose: Boolean(o.noClose) };
  const close = (result = null) => {
    if (!bd.isConnected) return;
    detachTrap();
    bd.remove();
    dropLayer(entry);
    restoreFocus(prevFocus);
    if (o.onClose) o.onClose(result);
  };
  entry.close = close;

  if (o.stack) {
    box.append(el('div', { class: 'gx-dlg__stack' },
      el('span', {
        class: `gx-dlg__ic${tone !== 'accent' ? ` gx-dlg__ic--${tone}` : ''}`,
        html: ic(o.icon || TONE_ICON[tone] || 'circle-info', 20),
      }),
      el('h2', { class: 'gx-dlg__title', text: o.title || '' })));
  } else {
    const head = el('div', { class: 'gx-sheet__head gx-sheet__head--top' });
    if (o.icon) {
      head.append(el('span', {
        class: `gx-sheet__ic${tone !== 'accent' ? ` gx-sheet__ic--${tone}` : ''}`,
        html: ic(o.icon, 19),
      }));
    }
    const tt = el('div', { class: 'gx-sheet__tt' }, el('h2', { class: 'gx-sheet__title', text: o.title || '' }));
    if (o.sub) tt.append(el('div', { class: 'gx-sheet__sub', text: o.sub }));
    head.append(tt);
    if (!o.noClose) {
      head.append(el('button', {
        type: 'button',
        class: 'gx-close',
        'aria-label': t('ui_dlg_close'),
        html: ic('xmark', 16),
        onclick: () => close(null),
      }));
    }
    box.append(head);
  }

  const body = el('div', { class: 'gx-dlg__body' });
  const foot = el('div', { class: 'gx-dlg__foot' });
  const setFoot = (btns) => {
    foot.innerHTML = '';
    (btns || []).filter(Boolean).forEach((b) => foot.append(b));
    foot.hidden = !foot.childNodes.length;
  };
  setFoot(o.foot);
  (o.blocks || []).flat().filter(Boolean).forEach((b) => body.append(b));

  box.append(body, foot);
  bd.append(box);
  bd.addEventListener('click', (ev) => {
    if (ev.target === bd && !o.noClose) close(null);
  });
  document.getElementById('layers').append(bd);
  pushLayer(entry);
  setTimeout(() => {
    const first = box.querySelector('input:not([type=hidden]), textarea, select');
    if (first && !isPhone()) first.focus();
  }, 30);

  return { el: bd, box, body, foot, close, setFoot };
}

export function openSheet(o = {}) {
  const prevFocus = document.activeElement;
  const bd = el('div', { class: `gx-bd${o.clear && !isPhone() ? ' gx-bd--clear' : ''}` });
  const box = el('aside', {
    class: `gx-sheet${o.wide ? ' gx-sheet--wide' : ''}${o.look ? ' gx-sheet--look' : ''}`,
    role: 'dialog',
    'aria-modal': 'true',
    'aria-label': o.title || null,
  });
  if (o.look) bd.style.zIndex = '24';
  const detachTrap = attachFocusTrap(box);

  const entry = { kind: 'sheet', el: bd, box };
  const close = () => {
    if (!box.isConnected) return;
    detachTrap();
    box.remove();
    bd.remove();
    dropLayer(entry);
    restoreFocus(prevFocus);
    if (o.onClose) o.onClose();
  };
  entry.close = close;
  bd.addEventListener('click', close);

  const head = el('div', { class: 'gx-sheet__head' });
  const body = el('div', { class: 'gx-sheet__body' });
  const foot = el('div', { class: 'gx-sheet__foot', hidden: true });
  box.append(head, body, foot);
  document.getElementById('layers').append(bd, box);
  pushLayer(entry);

  const closeBtn = () => el('button', {
    type: 'button',
    class: 'gx-close',
    'aria-label': t('ui_dlg_close'),
    html: ic('xmark', 16),
    onclick: close,
  });
  const setHead = (nodes) => {
    head.innerHTML = '';
    (nodes || []).filter(Boolean).forEach((x) => head.append(x));
  };
  const setFoot = (btns) => {
    foot.innerHTML = '';
    (btns || []).filter(Boolean).forEach((b) => foot.append(b));
    foot.hidden = !foot.childNodes.length;
  };
  if (o.title) {
    setHead([
      o.icon ? el('span', { class: `gx-sheet__ic${o.tone ? ` gx-sheet__ic--${o.tone}` : ''}`, html: ic(o.icon, 18) }) : null,
      el('div', { class: 'gx-sheet__tt' },
        el('h2', { class: 'gx-sheet__title', text: o.title }),
        o.sub ? el('div', { class: 'gx-sheet__sub', text: o.sub }) : null),
      closeBtn(),
    ]);
  }
  return { el: box, bd, head, body, foot, close, setHead, setFoot, closeBtn };
}

export function confirmDialog({ title, text, okLabel, danger = false, warn = '', icon: ico }) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (val) => { if (!settled) { settled = true; resolve(val); } };
    const dlg = openDialog({
      stack: true,
      alert: true,
      icon: ico || (danger ? 'triangle-exclamation' : 'circle-info'),
      tone: danger ? 'danger' : 'accent',
      title,
      onClose: () => finish(false),
      blocks: [
        text ? U.p(text, { lg: true }) : null,
        warn ? U.al('warning', null, warn) : null,
      ],
    });
    dlg.setFoot([
      U.btn(t('ui_lib_arm_cancel'), 'tertiary', () => { finish(false); dlg.close(); }, { md: true }),
      U.btn(okLabel || t('ui_btn_confirm'), danger ? 'danger' : 'primary', () => { finish(true); dlg.close(); }, { md: true }),
    ]);
  });
}

// Typed confirmation dialog: accepts localized display word AND any alternate valid words
// (e.g. both RU and EN CONFIRM_WORDS, or exact user name for deletion) and resolves with
// the exact matched string typed by the operator, or null if cancelled.
export function typedConfirm({ title, text, word, altWords = [], warn = '', okLabel, icon: ico, extra = [] }) {
  const accepted = Array.from(new Set([word, ...altWords].filter(Boolean)));
  return new Promise((resolve) => {
    let settled = false;
    const finish = (val) => { if (!settled) { settled = true; resolve(val); } };
    const inp = U.input({ mono: true, lg: true, ac: 'off', ph: word });
    inp.setAttribute('autocapitalize', 'off');
    inp.setAttribute('autocorrect', 'off');
    const caseHint = el('span', { class: 'gx-hint gx-hint--bad', text: t('ui_type_case_hint'), hidden: true });

    let dlg = null;
    const okBtn = U.btn(okLabel || t('ui_btn_confirm'), 'danger', () => {
      const val = inp.value.trim();
      if (accepted.includes(val)) {
        finish(val);
        if (dlg) dlg.close();
      }
    }, { md: true, dis: true });

    inp.addEventListener('input', () => {
      const val = inp.value.trim();
      const matched = accepted.includes(val);
      okBtn.disabled = !matched;
      inp.classList.toggle('is-good', matched);
      const ciMatch = accepted.some((w) => w.toLowerCase() === val.toLowerCase());
      caseHint.hidden = matched || !ciMatch;
    });
    inp.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter' && !okBtn.disabled) {
        ev.preventDefault();
        const val = inp.value.trim();
        if (accepted.includes(val)) {
          finish(val);
          if (dlg) dlg.close();
        }
      }
    });

    dlg = openDialog({
      stack: true,
      alert: true,
      icon: ico || 'triangle-exclamation',
      tone: 'danger',
      title,
      onClose: () => finish(null),
      blocks: [
        text ? U.p(text, { lg: true }) : null,
        warn ? U.al('warning', null, warn) : null,
        ...extra,
        U.field(t('ui_dlg_type_word'), inp, { word }),
        caseHint,
      ],
    });
    dlg.setFoot([
      U.btn(t('ui_lib_arm_cancel'), 'tertiary', () => { finish(null); dlg.close(); }, { md: true }),
      okBtn,
    ]);
    setTimeout(() => inp.focus(), 40);
  });
}

// ── Command Palette (⌘K / Ctrl+K) ───────────────────────────────────────
let cmdOpen = null;

export function closeCommandPalette() {
  if (cmdOpen) cmdOpen.close();
}

export function openCommandPalette(getItems) {
  if (cmdOpen) {
    cmdOpen.focus();
    return;
  }
  const prevFocus = document.activeElement;
  const allItems = (typeof getItems === 'function' ? getItems() : getItems) || [];
  const bd = el('div', { class: 'gx-cmd-bd' });
  const box = el('div', { class: 'gx-cmd', role: 'dialog', 'aria-modal': 'true', 'aria-label': t('ui_cmd_placeholder') });
  const inp = el('input', { type: 'text', placeholder: t('ui_cmd_placeholder'), autocomplete: 'off', spellcheck: 'false' });
  const listEl = el('div', { class: 'gx-cmd__list' });
  const detachTrap = attachFocusTrap(box);

  const entry = { kind: 'cmd', el: bd };
  const close = () => {
    if (!bd.isConnected) return;
    detachTrap();
    bd.remove();
    box.remove();
    dropLayer(entry);
    cmdOpen = null;
    restoreFocus(prevFocus);
  };
  entry.close = close;
  bd.addEventListener('click', close);

  let activeIdx = 0;
  let visible = [];
  let rowBtns = [];

  const syncActiveRow = () => {
    for (let i = 0; i < rowBtns.length; i += 1) {
      const on = i === activeIdx;
      rowBtns[i].classList.toggle('is-active', on);
      if (on && rowBtns[i].scrollIntoView) {
        rowBtns[i].scrollIntoView({ block: 'nearest' });
      }
    }
  };

  const draw = () => {
    const q = inp.value.trim().toLowerCase();
    visible = allItems.filter((it) => {
      if (!q) return true;
      const hay = `${it.label || ''} ${it.group || ''} ${it.hint || ''} ${it.keys || ''}`.toLowerCase();
      return q.split(/\s+/).every((part) => hay.includes(part));
    });
    if (activeIdx >= visible.length) activeIdx = 0;
    listEl.innerHTML = '';
    rowBtns = [];
    if (!visible.length) {
      listEl.append(el('div', { class: 'gx-cmd__empty', text: t('ui_cmd_empty', inp.value.trim()) }));
      return;
    }
    let lastGroup = '';
    visible.forEach((it, idx) => {
      if (it.group && it.group !== lastGroup) {
        lastGroup = it.group;
        listEl.append(el('div', { class: 'gx-cmd__g', text: it.group }));
      }
      const btn = el('button', {
        type: 'button',
        class: `gx-cmd__i${idx === activeIdx ? ' is-active' : ''}`,
        onmouseenter: () => {
          if (activeIdx === idx) return;
          activeIdx = idx;
          for (let j = 0; j < rowBtns.length; j += 1) {
            rowBtns[j].classList.toggle('is-active', j === activeIdx);
          }
        },
        onclick: () => {
          close();
          if (it.go) it.go();
        },
      },
      icon(it.icon || 'chevron-right', 16),
      el('span', { text: it.label }),
      it.hint ? el('span', { class: 'gx-cmd__h', text: it.hint }) : null);
      rowBtns.push(btn);
      listEl.append(btn);
    });
    const activeNode = rowBtns[activeIdx];
    if (activeNode && activeNode.scrollIntoView) activeNode.scrollIntoView({ block: 'nearest' });
  };

  inp.addEventListener('input', () => {
    activeIdx = 0;
    draw();
  });
  inp.addEventListener('keydown', (ev) => {
    if (ev.key === 'ArrowDown') {
      ev.preventDefault();
      if (visible.length) { activeIdx = (activeIdx + 1) % visible.length; syncActiveRow(); }
    } else if (ev.key === 'ArrowUp') {
      ev.preventDefault();
      if (visible.length) { activeIdx = (activeIdx - 1 + visible.length) % visible.length; syncActiveRow(); }
    } else if (ev.key === 'Home') {
      if (visible.length && inp.selectionStart === 0 && inp.selectionEnd === 0) {
        ev.preventDefault();
        activeIdx = 0;
        syncActiveRow();
      }
    } else if (ev.key === 'End') {
      if (visible.length && inp.selectionStart === inp.value.length) {
        ev.preventDefault();
        activeIdx = visible.length - 1;
        syncActiveRow();
      }
    } else if (ev.key === 'Enter') {
      ev.preventDefault();
      const picked = visible[activeIdx];
      if (picked) {
        close();
        if (picked.go) picked.go();
      }
    }
  });

  const kbdHint = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || '') ? '⌘K · /' : 'Ctrl K · /';

  box.append(
    el('div', { class: 'gx-cmd__in' },
      icon('magnifier', 16),
      inp,
      el('button', {
        type: 'button',
        class: 'gx-cmd__esc',
        'aria-label': t('ui_dlg_close'),
        text: 'Esc',
        onclick: close,
      })),
    listEl,
    el('div', { class: 'gx-cmd__foot' },
      el('span', { text: t('ui_cmd_enter') }),
      el('span', { text: t('ui_cmd_esc') }),
      el('span', { text: kbdHint })));

  document.getElementById('layers').append(bd, box);
  pushLayer(entry);
  cmdOpen = { close, focus: () => inp.focus() };
  draw();
  inp.focus();
  setTimeout(() => { if (inp.isConnected) inp.focus(); }, 20);
}
