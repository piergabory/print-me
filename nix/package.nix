{
  runCommand,
  makeWrapper,
  python3,
  dejavu_fonts,
}:

let
  python = python3.withPackages (ps: [
    ps.pillow
    ps.geoip2
  ]);
in
runCommand "print-me" { nativeBuildInputs = [ makeWrapper ]; } ''
  mkdir -p "$out/lib/print-me" "$out/bin"
  cp ${../app.py} "$out/lib/print-me/app.py"
  cp -r ${../printer} "$out/lib/print-me/printer"
  cp -r ${../static} "$out/lib/print-me/static"
  makeWrapper ${python}/bin/python3 "$out/bin/print-me" \
    --add-flags "-B $out/lib/print-me/app.py" \
    --set-default FONT_PATH "${dejavu_fonts}/share/fonts/truetype/DejaVuSans.ttf"
''
