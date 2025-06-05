{
  description = "Gold";

  inputs = {
    nixpkgs.url = "github:nixos/nixpkgs/nixos-25.05";
    flake-utils.url = "github:numtide/flake-utils";
  };

  outputs = {
    self,
    nixpkgs,
    flake-utils,
    ...
  }:
    flake-utils.lib.eachDefaultSystem (system: let
      pkgs = nixpkgs.legacyPackages.${system};
      pyproject = pkgs.lib.importTOML ./pyproject.toml;
      python = pkgs.python313.override {
        self = python;
        packageOverrides = pyfinal: pyprev: {
          # An editable package with a script that loads our mutable location
          editablePackage = pyfinal.mkPythonEditablePackage {
            # Inherit project metadata from pyproject.toml
            pname = pyproject.project.name;
            inherit (pyproject.project) version;

            # The editable root passed as a string
            root = "$REPO_ROOT"; # Use environment variable expansion at runtime

            # Inject a script (other PEP-621 entrypoints are also accepted)
            inherit (pyproject.project) scripts;
          };
        };
      };
      pythonEnv = python.withPackages (ps: [ps.editablePackage]);
      pythonPackages = pkgs.python313Packages;
      dependencies = with pythonPackages; [
        # application dependencies
        httpx
        joblib
        openai
        pydantic
        python-dateutil
        requests
        rich
        scikit-learn
        textual-dev
        textual-serve
        textual
        tqdm
        playwright
        # development dependencies
        pytest
        # pyright
        ruff
      ];
    in {
      devShells.default = pkgs.mkShell {
        PLAYWRIGHT_BROWSERS_PATH = "${pkgs.playwright-driver.browsers}";
        packages = [pythonEnv];
        buildInputs = dependencies;
        shellHook = ''
          export REPO_ROOT=$(git rev-parse --show-toplevel)
        '';
      };
    });
}
