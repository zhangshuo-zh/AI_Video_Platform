"""Controlled character dataset vocabulary. No caption text is sent to the vision model."""
import time
from . import training_images

FIELDS = {
    'view': ['正面', '左斜侧', '右斜侧', '左侧', '右侧', '侧面未定向', '背面'],
    'frame': ['近景', '半身', '全身', '局部'],
    'expression': ['平静', '微笑', '惊讶', '害羞', '认真', '委屈', '愤怒', '其他', '不可见'],
    'collar': ['可见', '不可见'],
    'pattern': ['可见', '不可见'],
    'belt': ['可见', '不可见'],
    'prop': ['未见', '局部', '完整', '手持', '特写'],
}
OPTIONS = {key: [*values, '待核对'] for key, values in FIELDS.items()}
CODES = {
    'view': 'front three_quarter_left three_quarter_right profile_left profile_right profile back',
    'frame': 'headshot upper_body full_body detail',
    'expression': 'neutral smile surprised shy serious sad angry other hidden',
    'collar': 'visible hidden', 'pattern': 'visible hidden', 'belt': 'visible hidden',
    'prop': 'absent partial complete held closeup',
}
WIRE = {k: v.split() + ['unknown'] for k, v in CODES.items()}
PROMPT = """Describe only the single character visible. For view, if both shoulders are facing the camera
and both eyes are equally visible, choose front even when the eyes look sideways. Profile means only one eye
and shoulder visible. Left/right is the direction the nose points on screen. If the head is cropped off
use unknown. For frame, head and shoulders is headshot, down to waist is upper_body, only if feet
are included use full_body. A cropped torso without face is detail. For expression use hidden ONLY
if face is invisible, otherwise describe the facial emotion. Check clothing collar, fabric pattern, waist belt.
Prop means a weapon or carried object, never count jewelry or belt. Look for a sword at the waist.
Only mark complete when both handle and entire scabbard are visible, partial if cut off by image border.
Use held only for a grip in the hand. Do not infer invisible details."""


DETAIL_PROMPT = """观察一张角色训练图，按像素可见内容判定，不推断画外细节。view 为身体朝向，鼻尖和身体朝画面左是左侧，
朝画面右是右侧，约45度为斜侧。正脸只斜眼看仍是正面。看不到头的细节图用待核对。
frame 为景别，包含脚的全身，头肩近景，至腰或大腿半身，无完整脸和脚的裁切用局部。
expression 看不见脸为不可见。collar 领口、pattern 衣料纹样、belt 腰带分别判断能否看清。
prop 指随身武器或手中物品，头饰腰带衣纹不算。通看腰间剑柄及细长剑鞘，只有柄或不全为局部，
能看全为完整，手握为手持，专门展示道具细节才是特写。没有可见道具时选未见，不确定用待核对。"""


def inspect(address, image):
    encoded = [training_images.jpeg(image)]
    detail = training_images.recognize(address, encoded, DETAIL_PROMPT, OPTIONS, time.monotonic() + 110)
    result = training_images.recognize(address, encoded, PROMPT, WIRE, time.monotonic() + 110)
    pose = {k: OPTIONS[k][WIRE[k].index(v)] for k, v in result.items()}
    return [detail, pose]


DIRECTION = '''Study the figure from the viewer's perspective. If both eyes are visible with both shoulders facing the viewer, answer front. If the figure is turned sideways showing one eye only, compare the nose to the back of the head. Answer left if the nose is closer to the left image border, right if closer to the right border. Use other for back/oblique views or unknown for occlusion.'''
PROFILE_FIELDS = dict(view=('front', 'left', 'right', 'other', 'unknown'))


def check_profile(address, encoded, target, deadline):
    """Independently describe the candidate without the intended direction or reference image."""
    evidence = training_images.recognize(address, [encoded], DIRECTION, PROFILE_FIELDS, deadline)
    if evidence['view'] == 'front':
        state = 'mismatch'
    elif evidence['view'] == target:
        state = 'match'
    else:
        # Direction alone is unreliable on stylized portraits. A conflict needs an explanation.
        state = 'uncertain'
    return state, evidence
