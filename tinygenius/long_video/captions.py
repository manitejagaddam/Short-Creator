import math

import cv2
import numpy as np


def phrases(text):
    words = text.split()
    count = max(1, math.ceil(len(words) / 5))
    return [" ".join(words[i*len(words)//count:(i+1)*len(words)//count]) for i in range(count)]


def _card(page, text, accent=False):
    page.evaluate("""([text,accent]) => {
        const el = document.querySelector('div');
        el.textContent=text;
        el.style.color=accent?'#ffdf69':'white';
        for(let n=58;n>=24;n-=2){
          el.style.fontSize=n+'px';
          if(el.offsetWidth<=1500 && el.offsetHeight<390) break;
        }
    }""", [text, accent])
    data = page.locator("div").screenshot(omit_background=True, animations="disabled")
    return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)
