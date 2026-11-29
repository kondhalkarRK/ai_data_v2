from pathlib import Path
import importlib.util
import pypdfium2 as pdfium
from pypdf import PdfReader
from PIL import Image, ImageDraw

base=Path(r'E:\ai_data_rag\ai_data_v2\askdb')
qa=base/'tmp/vm-guide-render'
pdf=qa/'guide.pdf'
spec=importlib.util.spec_from_file_location('render_docx', r'C:\Users\rahul\.codex\plugins\cache\openai-primary-runtime\documents\26.1123.11515\skills\documents\render_docx.py')
mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
# Word replaces unavailable LibreOffice; PDFium replaces unavailable Poppler.
# The packaged rasterize function still handles output naming and QA files.
mod.convert_to_pdf=lambda *args,**kwargs: (str(pdf), 'Rendered by Microsoft Word')
def convert(path, dpi, output_folder, **kwargs):
    result=[]
    with pdfium.PdfDocument(path) as source:
        for i in range(len(source)):
            page=source[i]
            im=page.render(scale=dpi/72).to_pil()
            target=Path(output_folder)/f'page0001-{i+1:02}.png'
            im.save(target); result.append(str(target))
    return result
mod.convert_from_path=convert
pages=mod.rasterize(str(base/'docs/Scio_Azure_VM_Setup_Guide.docx'), str(qa), 120, False, False)
reader=PdfReader(pdf)
for i,p in enumerate(reader.pages):
    txt=p.extract_text()
    lines=[s for s in txt.splitlines() if s.strip()]
    print(i+1,len(txt),lines[0][:80])
thumbs=[]
for path in pages:
    im=Image.open(path).convert('RGB'); im.thumbnail((360,510))
    tile=Image.new('RGB',(380,540),'#e5e7eb'); tile.paste(im,((380-im.width)//2,10))
    ImageDraw.Draw(tile).text((10,520),Path(path).stem,fill='black'); thumbs.append(tile)
cols=3; rows=(len(thumbs)+cols-1)//cols
sheet=Image.new('RGB',(cols*380,rows*540),'white')
for i,t in enumerate(thumbs): sheet.paste(t,((i%cols)*380,(i//cols)*540))
sheet.save(qa/'contact.png')
print('Rendered',len(pages),'pages')
