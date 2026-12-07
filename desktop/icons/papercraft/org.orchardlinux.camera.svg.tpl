<svg xmlns="http://www.w3.org/2000/svg" width="512" height="512" viewBox="0 0 512 512">
  <title>Camera</title>
  <desc>A camera seen from the front: a wide body in the main color under a top plate in the highlight, a pale prism block on the top left, a shutter button in red on the top right, a small viewfinder window in the plate, a grip down the left side, and a large pale lens ring around a dark lens with a glint, each piece with a hard shadow.</desc>
  <defs>
    <linearGradient id="main" x1="0" y1="0" x2="1" y2="1">
      <stop stop-color="{{ icon_main }}"/>
      <stop offset="1" stop-color="{{ icon_main_end }}"/>
    </linearGradient>
    <clipPath id="body">
      <rect x="72" y="160" width="368" height="236" rx="14"/>
    </clipPath>
  </defs>
  <g transform="translate(256 256) scale(1.2) translate(-256 -260)">
    <!-- The shutter button and the prism block, behind the body. -->
    <rect x="332" y="136" width="60" height="40" rx="8" fill="{{ icon_shadow }}" transform="translate(0 8)"/>
    <rect x="332" y="136" width="60" height="40" rx="8" fill="{{ icon_red }}"/>
    <path d="M104 176V126Q104 116 114 116H218Q228 116 228 126V176Z" fill="{{ icon_shadow }}" transform="translate(0 8)"/>
    <path d="M104 176V126Q104 116 114 116H218Q228 116 228 126V176Z" fill="{{ icon_paper }}"/>
    <!-- The body; one hard shadow, as Hype's slides. -->
    <rect x="72" y="160" width="368" height="236" rx="14" fill="{{ icon_shadow }}" transform="translate(0 8)"/>
    <g clip-path="url(#body)">
      <rect x="72" y="160" width="368" height="236" fill="url(#main)"/>
      <!-- The top plate, in the highlight. -->
      <rect x="72" y="160" width="368" height="64" fill="{{ icon_mark }}"/>
      <!-- The grip down the left side. -->
      <rect x="72" y="224" width="52" height="172" fill="{{ icon_shadow }}" opacity=".25"/>
    </g>
    <!-- The viewfinder window in the plate. -->
    <rect x="360" y="178" width="52" height="28" rx="8" fill="{{ icon_shadow }}" opacity=".35"/>
    <rect x="368" y="185" width="36" height="14" rx="5" fill="{{ icon_paper }}"/>
    <!-- The lens ring, raised off the body. -->
    <circle cx="268" cy="292" r="100" fill="{{ icon_shadow }}" transform="translate(0 8)"/>
    <circle cx="268" cy="292" r="100" fill="{{ icon_paper }}"/>
    <!-- The lens: a dark barrel, the glass inside it, a glint. -->
    <circle cx="268" cy="292" r="74" fill="{{ icon_shadow }}"/>
    <circle cx="268" cy="292" r="54" fill="{{ icon_body }}" stroke="{{ icon_edge }}" stroke-width="3"/>
    <circle cx="268" cy="292" r="30" fill="{{ icon_ink }}" opacity=".55"/>
    <circle cx="246" cy="270" r="12" fill="{{ icon_paper }}"/>
  </g>
</svg>
