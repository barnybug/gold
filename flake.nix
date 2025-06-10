{
  description = "Gold";

  inputs = {
    nixpkgs.url = "github:nixos/nixpkgs/nixos-25.05";
    flake-utils.url = "github:numtide/flake-utils";
    pyproject-nix.url = "github:pyproject-nix/pyproject.nix";
    pyproject-nix.inputs.nixpkgs.follows = "nixpkgs";
  };

  outputs = {
    nixpkgs,
    flake-utils,
    pyproject-nix,
    ...
  }:
    flake-utils.lib.eachDefaultSystem (system: let
      pkgs = nixpkgs.legacyPackages.${system};
      project = pyproject-nix.lib.project.loadPyproject {
        projectRoot = ./.;
      };
      python = pkgs.python313.override {
        self = python;
        packageOverrides = pyfinal: pyprev: {
          goldDev =
            pyfinal.mkPythonEditablePackage
            (project.renderers.mkPythonEditablePackage {inherit python;});
        };
      };
      devEnv = python.withPackages (project.renderers.withPackages {
        inherit python;
        groups = ["dev"];
        extraPackages = ps: [ps.goldDev];
      });
    in {
      devShells.default = pkgs.mkShell {
        PLAYWRIGHT_BROWSERS_PATH = "${pkgs.playwright-driver.browsers}";
        packages = [devEnv];
      };
    });
}
