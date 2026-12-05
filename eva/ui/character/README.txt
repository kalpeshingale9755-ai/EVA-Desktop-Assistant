EVA 3D character
1) Save this file next to character.html and name it three.min.js :
   https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js
   (without it, the page tries the internet and the character stays empty if offline)
2) Load character.html?clean in the QtWebEngine view (no buttons, transparent background).
   The view's page background must be transparent too.
3) Python calls (runJavaScript):
   eva.setState('LISTENING')  BACKGROUND WAKING LISTENING PROCESSING EXECUTING RESPONDING ERROR
   eva.setMode('conversation') / eva.setMode('command')
   eva.setSpeaking(true/false)   eva.setVoiceLevel(0..1)   eva.raiseHand()
To test in Chrome: open character.html, press F12, Console, type eva.setState("LISTENING") (no buttons anymore).
