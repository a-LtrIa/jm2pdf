from setuptools import find_packages, setup

setup(
    name="jm2pdf",
    version="0.2.0",
    description="下载 JMComic 漫画并合并为 PDF",
    packages=find_packages(exclude=("tests",)),
    python_requires=">=3.10",
    install_requires=[
        "jmcomic>=2.7.15,<3",
        "Pillow>=9.0",
        "img2pdf>=0.5.0",
    ],
    entry_points={
        "console_scripts": [
            "jm=jm2pdf.main:main",
            "jm2pdf=jm2pdf.main:main",
        ],
    },
)