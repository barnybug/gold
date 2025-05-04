{
  description = "Basic flake using uv2nix";

  inputs = {
    uv2nix = {
      url = "github:pyproject-nix/uv2nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };

  outputs = {nixpkgs, ...}: let
    pkgs = nixpkgs.legacyPackages.x86_64-linux;
    python = pkgs.python313;
    shells = {
      default = pkgs.mkShell {
        packages = with pkgs; [
          python
          pyright
          ruff
          uv
        ];
        LD_LIBRARY_PATH = with pkgs; lib.makeLibraryPath [zlib stdenv.cc.cc]; # numpy
        UV_PYTHON_DOWNLOADS = "never";
        shellHook = ''
          unset PYTHONPATH
          export PATH=$PWD/.venv/bin:$PATH
          PYTHON=$(which python)
          jq -n --arg python $PYTHON '{"venv": $python, "venvPath": $python}' > pyrightconfig.json
        '';
      };
    };
  in {
    devShells.x86_64-linux = shells;
  };
}
