import re
from pathlib import Path

from setuptools import find_namespace_packages, setup


HERE = Path(__file__).parent
REPOSITORY = "https://github.com/bjornhagstrom/ckanext-ai-translation/blob/main/"
RAW = "https://raw.githubusercontent.com/bjornhagstrom/ckanext-ai-translation/main/"


def long_description():
    """The README for PyPI, with links and images that work outside the repository (an image needs the raw file, a page
    of GitHub does not show as one)."""
    text = (HERE / "README.md").read_text(encoding="utf-8")
    text = re.sub(r"!\[([^\]]*)\]\((?!https?://)([^)]+)\)", lambda m: "![" + m.group(1) + "](" + RAW + m.group(2) + ")", text)
    return re.sub(r"(?<!!)\[([^\]]*)\]\((?!https?://|#|mailto:)([^)]+)\)", lambda m: "[" + m.group(1) + "](" + REPOSITORY + m.group(2) + ")", text)


setup(
    name="ckanext-ai-translation",
    version="0.1.3",
    description="AI translations of CKAN dataset metadata into the portal's languages, read and applied by an editor",
    long_description=long_description(),
    long_description_content_type="text/markdown",
    author="Bjorn Hagstrom",
    author_email="bjorn@hagstrom.nu",
    url="https://github.com/bjornhagstrom/ckanext-ai-translation",
    project_urls={
        "Source": "https://github.com/bjornhagstrom/ckanext-ai-translation",
        "Changelog": "https://github.com/bjornhagstrom/ckanext-ai-translation/blob/main/CHANGELOG.md",
        "Issues": "https://github.com/bjornhagstrom/ckanext-ai-translation/issues",
    },
    packages=find_namespace_packages(include=["ckanext", "ckanext.*"]),
    # The legacy declaration of the ckanext namespace, as CKAN and most extensions have it: the wheel then installs a
    # -nspkg.pth file that adds this package's directory to ckanext's path. Without it, a CKAN whose ckanext/__init__.py uses
    # pkg_resources.declare_namespace (setuptools before 81) does not see the package unless another extension declares it.
    namespace_packages=["ckanext"],
    include_package_data=True,
    # The AI connection (service, model, key, the call itself) is ckanext-ai-connector's; API 3 has the purposes and names.
    # pydantic checks the AI's answer.
    install_requires=["ckanext-ai-connector>=0.3,<0.4", "pydantic>=2,<3"],
    license="MIT",
    python_requires=">=3.10",
    classifiers=[
        "Development Status :: 3 - Alpha",
        "License :: OSI Approved :: MIT License",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "Programming Language :: Python :: 3.13",
        "Programming Language :: Python :: 3.14",
        "Topic :: Internet :: WWW/HTTP :: Dynamic Content",
    ],
    entry_points={
        "ckan.plugins": [
            "ai_translation=ckanext.ai_translation.plugin:AITranslationPlugin",
        ],
        # Only used with ckanext-dcat installed (dcat_keywords.py).
        "ckan.rdf.profiles": [
            "ai_translation_keywords=ckanext.ai_translation.dcat_keywords:AITranslationKeywordsProfile",
        ],
    },
)
