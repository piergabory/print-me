{
  runCommand,
  makeWrapper,
  python3,
  dejavu_fonts,
  lib,
}:

let
  python = python3.withPackages (ps: [
    ps.pillow
    ps.geoip2
  ]);
in
runCommand "print-me"
  {
    nativeBuildInputs = [ makeWrapper ];
    meta = {
      description = "An in-memory thermal printer web service";
      license = [
        lib.licenses.agpl3Only
        lib.licenses.ofl
      ];
      mainProgram = "print-me";
      platforms = lib.platforms.linux;
    };
  }
  ''
    mkdir -p "$out/lib/print-me" "$out/bin"
    cp ${../app.py} "$out/lib/print-me/app.py"
    cp -r ${../printer} "$out/lib/print-me/printer"
    cp -r ${../static} "$out/lib/print-me/static"
    install -Dm644 ${../LICENSE} "$out/share/licenses/print-me/LICENSE"
    makeWrapper ${python}/bin/python3 "$out/bin/print-me" \
      --add-flags "-B $out/lib/print-me/app.py" \
      --set-default FONT_PATH "${dejavu_fonts}/share/fonts/truetype/DejaVuSans.ttf"
  ''
