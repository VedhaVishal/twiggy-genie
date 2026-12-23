// Dish photos by name. A dish with no fitting photo keeps its icon: better that than a picture
// of the wrong food (or of meat on a vegetarian dish). Credits: /photo-credits.txt
const RULES = [
  [/vada pav|chole bhature/i, null],
  [/dosa/i, 'dosa'],
  [/idli/i, 'idli'],
  [/vada/i, 'vada'],
  [/(chicken|mutton) biryani/i, 'biryani'],
  [/egg fried rice/i, 'eggrice'],
  [/butter chicken/i, 'chicken'],
  [/paneer.*salad|quinoa salad/i, 'salad'],
  [/paneer (butter|tikka)|kadai paneer/i, 'paneer'],
  [/thali/i, 'thali'],
  [/pani puri/i, 'chaat'],
  [/pav bhaji/i, 'pavbhaji'],
  [/gulab jamun/i, 'dessert'],
  [/paratha/i, 'bread'],
]

export const photoKey = (name = '') => RULES.find(([re]) => re.test(name))?.[1] || null
