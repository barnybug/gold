{
  pkgs,
  lib,
  ...
}: {
  packages = [
    pkgs.git
    pkgs.zlib
    pkgs.nodejs
    pkgs.playwright-driver.browsers
  ];
  env.PLAYWRIGHT_BROWSERS_PATH = "${pkgs.playwright-driver.browsers}";
  env.PLAYWRIGHT_NODEJS_PATH = "${lib.getExe pkgs.nodejs}";

  languages.python = {
    enable = true;
    venv.enable = true;
    uv.enable = true;
    uv.sync.enable = true;
  };
}
